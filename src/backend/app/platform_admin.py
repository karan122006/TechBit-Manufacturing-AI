"""Make a TechBit staff account (sees every company's subscription and records payments).

    python -m app.platform_admin staff@techbit.my
The account must already exist (sign up first). Run on the server; there is no web route for this.
"""
import sys

from app.database import SessionLocal
from app.models.user import User


def main(email: str) -> int:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == email).first()
        if user is None:
            print(f"No account for {email}; sign up first.")
            return 1
        user.is_superuser = True
        db.commit()
        print(f"{email} is now TechBit staff.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
