import os
from tempfile import NamedTemporaryFile

from cryptography.fernet import Fernet


def vault(db_path):
    configured = os.getenv("PANEL_CREDENTIAL_KEY")
    if configured:
        return Fernet(configured.encode("ascii"))
    path = db_path.with_suffix(".key")
    if not path.exists():
        # Publish a complete key even when two workers initialize at once.
        with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
            temporary.write(Fernet.generate_key())
        try:
            os.link(temporary.name, path)
        except FileExistsError:
            pass
        finally:
            os.unlink(temporary.name)
    return Fernet(path.read_bytes())
