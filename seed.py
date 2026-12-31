from __future__ import annotations

from app.db import db_session, init_db

SEED_USERS = [
    ("STAFF01", "Dr. Meenakshi Sundaram", "staff"),
    ("STU01", "Arjun Krishnan", "student"),
    ("STU02", "Priya Dharshini", "student"),
    ("STU03", "Karthik Subramanian", "student"),
    ("STU04", "Divya Narayanan", "student"),
    ("STU05", "Vignesh Balaji", "student"),
    ("STU06", "Ananya Raman", "student"),
]


def seed() -> None:
    init_db()
    with db_session() as conn:
        for user_id, name, role in SEED_USERS:
            conn.execute(
                """
                INSERT INTO users (id, name, role)
                VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET name = excluded.name, role = excluded.role
                """,
                (user_id, name, role),
            )
    print(f"Seeded {len(SEED_USERS)} users (1 staff, 6 students).")


if __name__ == "__main__":
    seed()
