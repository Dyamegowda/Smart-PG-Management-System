"""Owner-only local password setup; the manager username always stays Gowda."""
import getpass
from manager_auth import LOCAL_HASH, MANAGER_USERNAME
from werkzeug.security import generate_password_hash

if __name__ == '__main__':
    print(f'Set the password for {MANAGER_USERNAME}. Keep it private.')
    password = getpass.getpass('New manager password: ')
    if not 8 <= len(password) <= 128 or not password.strip():
        raise SystemExit('Use 8 to 128 characters. A long unique password is recommended.')
    if password != getpass.getpass('Confirm manager password: '):
        raise SystemExit('Passwords do not match. Nothing changed.')
    LOCAL_HASH.parent.mkdir(exist_ok=True)
    LOCAL_HASH.write_text(generate_password_hash(password), encoding='ascii')
    print('Manager password updated locally. Restart the app; update the hosting secret if deployed.')
