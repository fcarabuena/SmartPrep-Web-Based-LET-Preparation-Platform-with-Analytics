"""Add the showcase accounts for presentations (safe to run more than once).

- Teacher "Sir Franz" (faculty) becomes the author of the Social Studies Major assessments
  and sends Francis a congratulatory feedback message.
- Student "Francis Sample User" (Social Studies major) takes every Social Studies Major
  assessment and scores 100% on the first attempt, so he ranks #1 on the
  Leaderboards > By course > Social Studies Major board.

Usage (Windows, from the project folder):
    $env:DATABASE_URL = "<your Neon connection string>"
    .venv\\Scripts\\python scripts\\add_showcase_users.py
    Remove-Item Env:DATABASE_URL
"""
import random
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

import app.models  # noqa: E402,F401
from app.db import SessionLocal  # noqa: E402
from app.models import Assessment, Attempt, Course, Message, Question, User  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services.assessments import _create_attempt, draw_question_ids, submit_attempt  # noqa: E402
from app.services.curriculum import seed_curriculum  # noqa: E402
from app.services.gamification import leaderboard  # noqa: E402
from app.services.seed_content import seed_badges, seed_extra_questions, seed_sample_questions  # noqa: E402
from app.services.settings_store import set_setting, threshold_for_attempt  # noqa: E402

COURSE = "Social Studies Major"
TEACHER = {"email": "franz@smartprep.demo", "name": "Sir Franz", "password": "Faculty123"}
STUDENT = {"email": "francis@smartprep.demo", "name": "Francis Sample User", "password": "Student123"}


def get_or_create(db, email, name, role, password, major=None) -> tuple[User, bool]:
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    if user:
        return user, False
    user = User(email=email, full_name=name, role=role, major=major, email_verified=True,
                password_hash=hash_password(password))
    db.add(user)
    db.commit()
    return user, True


def main() -> int:
    db = SessionLocal()
    try:
        seed_curriculum(db)
        seed_badges(db)
        seed_sample_questions(db)
        course = db.scalar(select(Course).where(Course.name == COURSE))
        pool = db.scalar(select(func.count(Question.id)).join(Question.topic)
                         .where(Question.status == "approved", Question.topic.has(course_id=course.id)))
        if not pool:
            seed_extra_questions(db)  # adds the Social Studies Major items (and the rest of the demo bank)

        teacher, t_new = get_or_create(db, TEACHER["email"], TEACHER["name"], "faculty", TEACHER["password"])
        student, s_new = get_or_create(db, STUDENT["email"], STUDENT["name"], "student", STUDENT["password"],
                                       major="social_studies")

        assessments = list(db.scalars(select(Assessment).where(Assessment.course_id == course.id,
                                                               Assessment.is_published.is_(True))))
        if not assessments:
            assessments = [Assessment(title=f"{COURSE} Practice Quiz", kind="practice", category_id=course.category_id,
                                      course_id=course.id, question_count=10, is_published=True)]
            db.add_all(assessments)
        for a in assessments:  # Sir Franz is the teacher of record for Social Studies
            a.created_by_id = teacher.id
            a.leaderboard_public = True
        db.commit()
        set_setting(db, "leaderboard_public", True)

        rng = random.Random(7)
        taken = 0
        for a in assessments:
            already = db.scalar(select(func.count(Attempt.id)).where(Attempt.user_id == student.id,
                                                                     Attempt.assessment_id == a.id))
            if already:
                continue
            # created directly (ignores open/due dates of old demo quizzes); first attempt, normal threshold
            ids = draw_question_ids(db, a, student, rng)
            at = _create_attempt(db, student, ids, a, 1, threshold_for_attempt(db, 1), rng, is_adaptive=False)
            for ans in at.answers:
                ans.chosen = db.get(Question, ans.question_id).correct
                ans.time_spent_seconds = rng.randint(18, 30)
            # a quick, perfect first attempt (shorter time also wins time-based tie-breaks)
            at.started_at = at.started_at - timedelta(seconds=sum(x.time_spent_seconds for x in at.answers))
            at.deadline_at = None
            db.commit()
            submit_attempt(db, at)
            taken += 1

        if not db.scalar(select(Message.id).where(Message.sender_id == teacher.id, Message.recipient_id == student.id)):
            msg = Message(sender_id=teacher.id, recipient_id=student.id, is_feedback=True,
                          subject="Congratulations, top of Social Studies!",
                          body="Excellent work, Francis! You topped the Social Studies Major leaderboard with perfect "
                               "first-attempt scores. Keep it up for the LET. — Sir Franz")
            db.add(msg)
            db.commit()
            msg.thread_id = msg.id
            db.commit()

        rows = leaderboard(db, "course", course.id, limit=3)
        print(f"Teacher: {teacher.full_name} <{teacher.email}> ({'created' if t_new else 'already existed'})")
        print(f"Student: {student.full_name} <{student.email}> ({'created' if s_new else 'already existed'}); "
              f"{taken} new perfect attempt(s)")
        print(f"\n{COURSE} leaderboard (top 3):")
        for r in rows:
            print(f"  #{r.rank} {r.name} — {r.label} (first-try passes: {r.first_passes})")
        top_ok = bool(rows) and rows[0].user_id == student.id
        print("\nFrancis is #1." if top_ok else "\nWARNING: Francis is not #1 — tell Claude what the board shows.")
        if t_new or s_new:
            print(f"\nSign-ins: {TEACHER['email']} / {TEACHER['password']} (2FA setup on first sign-in), "
                  f"{STUDENT['email']} / {STUDENT['password']}")
        return 0 if top_ok else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
