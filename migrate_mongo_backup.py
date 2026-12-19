"""Owner-run, non-destructive MongoDB backup inventory/check/merge.

Never pass credentials on the command line. The default mode is offline.
The merge requires a fresh preflight and an explicit local confirmation.
"""
import argparse
import getpass
import re
from pathlib import Path
from urllib.parse import urlsplit

import mysql.connector
from bson import decode_file_iter
from pymongo import MongoClient
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern


EXPECTED = {"profiles", "activity", "complaints", "feedback", "fs.files", "fs.chunks"}


class StopMigration(Exception):
    pass


def inventory(folder):
    data = {}
    for file in sorted(folder.glob("*.bson")):
        if file.stem not in EXPECTED:
            raise StopMigration("Unexpected collection in backup. Review before migration.")
        with file.open("rb") as stream:
            docs = list(decode_file_iter(stream))
        if any("_id" not in d for d in docs) or len({d["_id"] for d in docs}) != len(docs):
            raise StopMigration(f"{file.stem}: missing or duplicate document ID.")
        data[file.stem] = docs
    if not data:
        raise StopMigration("No BSON backup files found.")
    for name, docs in data.items():
        print(f"{name}: {len(docs)} source documents")
    if data.get("fs.files") or data.get("fs.chunks"):
        # This specific backup has no uploaded files. Never guess how to merge
        # a different GridFS backup with existing chunks and files.
        raise StopMigration("Non-empty GridFS backup needs a separate file integrity review.")
    return data


def resident_identities(dump_file):
    # Read source IDs and emails from the known mysqldump residents table.
    # Do not execute the dump: it includes DROP TABLE statements.
    sql = dump_file.read_text(encoding="utf-8-sig")
    lines = [line for line in sql.splitlines() if line.startswith("INSERT INTO `residents` VALUES ")]
    if not lines:
        raise StopMigration("Cannot find source residents in the SQL backup.")
    token = re.compile(r"\s*('(?:\\.|''|[^'\\])*'|NULL|-?\d+)\s*")
    escapes = {"0": "\x00", "n": "\n", "r": "\r", "t": "\t", "b": "\b", "Z": "\x1a"}

    def unquote(value):
        if value == "NULL":
            return None
        if not value.startswith("'"):
            return int(value)
        inner = value[1:-1].replace("''", "'")
        return re.sub(r"\\(.)", lambda m: escapes.get(m[1], m[1]), inner)

    identities = {}
    for line in lines:
        rest = line.removeprefix("INSERT INTO `residents` VALUES ").strip()
        pos = 0
        while pos < len(rest):
            if rest[pos] != "(":
                raise StopMigration("Unexpected residents dump format.")
            pos += 1
            values = []
            while True:
                match = token.match(rest, pos)
                if not match:
                    raise StopMigration("Cannot safely parse residents dump.")
                values.append(unquote(match[1]))
                pos = match.end()
                if pos >= len(rest):
                    raise StopMigration("Incomplete residents dump.")
                delimiter = rest[pos]
                pos += 1
                if delimiter == ")":
                    break
                if delimiter != ",":
                    raise StopMigration("Unexpected residents dump separator.")
            if len(values) != 9 or not isinstance(values[0], int) or not isinstance(values[5], str):
                raise StopMigration("Source residents schema does not match the expected nine columns.")
            if values[0] in identities:
                raise StopMigration("Duplicate source resident ID.")
            identities[values[0]] = values[5].strip().lower()
            if rest[pos:].strip() == ";":
                break
            if pos >= len(rest) or rest[pos] != ",":
                raise StopMigration("Unexpected residents statement ending.")
            pos += 1
    return identities


def sql_preflight(data, source_identities):
    refs = {doc["resident_id"] for docs in data.values() for doc in docs
            if doc.get("resident_id") is not None}
    if refs - source_identities.keys():
        raise StopMigration("Mongo backup contains resident IDs absent from the SQL backup.")
    host = input("Aiven MySQL hostname: ").strip()
    port = int(input("Aiven MySQL port: ").strip())
    user = input("Aiven MySQL username: ").strip()
    password = getpass.getpass("Aiven MySQL password (hidden): ")
    ca = Path(input("Path to Aiven CA certificate: ").strip().strip('"')).expanduser()
    if not ca.is_file():
        raise StopMigration("CA certificate not found.")
    with mysql.connector.connect(host=host, port=port, user=user, password=password,
                                 database="smart_pg", ssl_ca=str(ca), ssl_verify_cert=True,
                                 ssl_verify_identity=True, connection_timeout=15) as conn:
        with conn.cursor() as cursor:
            cursor.execute("SELECT id, email FROM residents")
            dest = {rid: email.strip().lower() for rid, email in cursor}
    if any(dest.get(rid) != source_identities[rid] for rid in refs):
        raise StopMigration("Aiven is missing source residents or an ID refers to a different email. Stop; reconcile SQL first.")
    print(f"Aiven resident identity check passed for {len(refs)} referenced residents.")


def compare(db, data, session=None, report=True):
    planned = {}
    for name, source in data.items():
        coll = db[name]
        existing_count = coll.count_documents({}, session=session)
        missing = []
        for doc in source:
            found = coll.find_one({"_id": doc["_id"]}, session=session)
            if found is not None and found != doc:
                raise StopMigration(f"{name}: conflicting existing document ID. No overwrite allowed.")
            if name == "profiles":
                if "resident_id" not in doc:
                    raise StopMigration("Profile missing its resident ID.")
                related = coll.find_one({"resident_id": doc["resident_id"]}, session=session)
                if related is not None and related != doc:
                    raise StopMigration("profiles: conflicting resident profile. No overwrite allowed.")
            if found is None:
                missing.append(doc)
        planned[name] = missing
        if report:
            print(f"{name}: Atlas={existing_count}; identical={len(source)-len(missing)}; missing={len(missing)}")
    return planned


def merge(db, data, client):
    with client.start_session() as session:
        def transaction(s):
            # Repeat all comparisons inside the transaction before the first write.
            plan = compare(db, data, session=s, report=False)
            for name, docs in plan.items():
                if docs:
                    db[name].insert_many(docs, ordered=True, session=s)
            return sum(map(len, plan.values()))

        inserted = session.with_transaction(
            transaction, read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"))
    remaining = compare(db, data)
    if any(remaining.values()):
        raise StopMigration("Post-merge verification found missing documents; investigate before retrying.")
    print(f"Merge verified: {inserted} inserted. Every source document is present and identical.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path, help="Directory containing smart_pg BSON files")
    parser.add_argument("--sql-backup", type=Path, help="Source SQL dump for safe resident ID verification")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Read-only cloud preflight")
    mode.add_argument("--apply", action="store_true", help="Preflight, then prompt before a transactional merge")
    args = parser.parse_args()
    data = inventory(args.backup)
    if not (args.check or args.apply):
        print("Offline inventory only. No cloud connection or transfer.")
        return
    if not args.sql_backup:
        raise StopMigration("Provide --sql-backup to verify resident identities.")
    sql_preflight(data, resident_identities(args.sql_backup))
    uri = getpass.getpass("Atlas mongodb+srv URI (hidden): ").strip()
    parsed = urlsplit(uri)
    if parsed.scheme != "mongodb+srv" or not (parsed.hostname or "").endswith(".mongodb.net"):
        raise StopMigration("Expected an Atlas mongodb+srv URI.")
    with MongoClient(uri, tls=True, tlsAllowInvalidCertificates=False,
                     tlsAllowInvalidHostnames=False, serverSelectionTimeoutMS=15000) as client:
        client.admin.command("ping")
        db = client["smart_pg"]
        planned = compare(db, data)
        count = sum(map(len, planned.values()))
        if not args.apply or not count:
            print(f"Read-only check complete. {count} documents missing; no writes.")
            return
        print("This will transfer the missing backup documents to Atlas smart_pg.")
        if input("Type MERGE to authorize this transfer: ") != "MERGE":
            print("Cancelled; no writes.")
            return
        merge(db, data, client)


if __name__ == "__main__":
    try:
        main()
    except StopMigration as exc:
        print("STOP:", exc)
        raise SystemExit(1)
    except Exception as exc:
        # Exceptions may include IPs, connection strings or document data.
        print("STOP: operation failed:", type(exc).__name__)
        raise SystemExit(1)
