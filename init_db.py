"""Create missing tables in the configured, already-created MySQL database."""
from pathlib import Path
from db import sql, init


def main():
    with sql(True) as cursor:
        for statement in Path(__file__).with_name('schema.sql').read_text(encoding='utf-8-sig').split(';'):
            statement = statement.strip()
            if statement.upper().startswith('CREATE TABLE IF NOT EXISTS'):
                cursor.execute(statement)
    init()
    print('MySQL tables and MongoDB indexes are ready.')


if __name__ == '__main__':
    main()
