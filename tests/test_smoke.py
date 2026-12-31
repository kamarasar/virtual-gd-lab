from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Isolate test DB & recordings before importing app modules
_tmp_dir = tempfile.TemporaryDirectory()
os.environ["DATABASE_PATH"] = str(Path(_tmp_dir.name) / "test_gd.db")
os.environ["RECORDINGS_DIR"] = str(Path(_tmp_dir.name) / "recordings")
os.environ["LIVEKIT_API_KEY"] = "devkey"
os.environ["LIVEKIT_API_SECRET"] = "secretsecretsecretsecretsecretsecret"
os.environ["GEMINI_API_KEY"] = "test-fake-key"

from fastapi.testclient import TestClient

from app import db, evaluator, main, whisper_service
from app.schemas import (
    GeminiEvidenceQuotes,
    GeminiScores,
    SessionEvaluationAI,
    StudentEvaluationAI,
)
from seed import seed


def _decode_jwt_payload(token: str) -> dict:
    payload_b64 = token.split(".")[1]
    payload_b64 += "=" * (-len(payload_b64) % 4)
    return json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8"))


class VirtualGDLabSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        db.init_db()
        seed()
        cls.client = TestClient(main.app)

    def _login(self, user_id: str) -> None:
        r = self.client.post("/api/auth/login", json={"user_id": user_id})
        self.assertEqual(r.status_code, 200, r.text)

    def test_full_step_by_step_flow(self) -> None:
        # Step 1: Login and assignment + role/assignment enforcement
        users_r = self.client.get("/api/users")
        self.assertEqual(users_r.status_code, 200)
        users = users_r.json()
        self.assertEqual(sum(1 for u in users if u["role"] == "staff"), 1)
        self.assertEqual(sum(1 for u in users if u["role"] == "student"), 6)

        # Unauthenticated request rejected
        self.assertEqual(self.client.get("/api/sessions").status_code, 401)

        # Student cannot create session
        self._login("STU01")
        r = self.client.post(
            "/api/sessions",
            json={"topic": "Should fail", "duration_minutes": 5, "student_ids": ["STU01", "STU02"]},
        )
        self.assertEqual(r.status_code, 403)

        # Staff creates session; validate 2..6 students
        self._login("STAFF01")
        bad = self.client.post(
            "/api/sessions",
            json={"topic": "Too few", "duration_minutes": 5, "student_ids": ["STU01"]},
        )
        self.assertEqual(bad.status_code, 422)

        create_r = self.client.post(
            "/api/sessions",
            json={
                "topic": "Should renewable energy replace coal immediately?",
                "duration_minutes": 10,
                "student_ids": ["STU01", "STU02"],
            },
        )
        self.assertEqual(create_r.status_code, 201, create_r.text)
        session = create_r.json()
        sid = session["id"]
        room_name = session["room_name"]

        # Unassigned student cannot see session or join
        self._login("STU03")
        my_sessions = self.client.get("/api/sessions").json()
        self.assertTrue(all(s["id"] != sid for s in my_sessions))
        self.assertEqual(self.client.get(f"/api/sessions/{sid}").status_code, 403)
        self.assertEqual(self.client.post(f"/api/sessions/{sid}/join").status_code, 403)

        # Step 2: LiveKit room token requires consent & is scoped to that room only
        self._login("STU01")
        self.assertEqual(self.client.post(f"/api/sessions/{sid}/join").status_code, 400)
        self.assertEqual(
            self.client.post(f"/api/sessions/{sid}/consent", json={"consent": True}).status_code, 200
        )
        join_r = self.client.post(f"/api/sessions/{sid}/join")
        self.assertEqual(join_r.status_code, 200, join_r.text)
        join_data = join_r.json()
        self.assertEqual(join_data["room_name"], room_name)
        jwt_payload = _decode_jwt_payload(join_data["token"])
        self.assertEqual(jwt_payload["sub"], "STU01")
        self.assertEqual(jwt_payload["video"]["room"], room_name)
        self.assertTrue(jwt_payload["video"]["roomJoin"])

        # STU02 consents too
        self._login("STU02")
        self.client.post(f"/api/sessions/{sid}/consent", json={"consent": True})

        # Step 3: Recording upload (with start offset)
        self._login("STU01")
        up1 = self.client.post(
            f"/api/sessions/{sid}/recordings",
            data={"start_offset_sec": "1.5"},
            files={"audio": ("STU01.webm", b"fake-webm-bytes-stu01", "audio/webm")},
        )
        self.assertEqual(up1.status_code, 200, up1.text)
        self.assertEqual(up1.json()["start_offset_sec"], 1.5)

        self._login("STU02")
        up2 = self.client.post(
            f"/api/sessions/{sid}/recordings",
            data={"start_offset_sec": "4.0"},
            files={"audio": ("STU02.webm", b"fake-webm-bytes-stu02", "audio/webm")},
        )
        self.assertEqual(up2.status_code, 200, up2.text)

        # Unassigned student cannot upload
        self._login("STU03")
        up3 = self.client.post(
            f"/api/sessions/{sid}/recordings",
            data={"start_offset_sec": "0.0"},
            files={"audio": ("STU03.webm", b"fake", "audio/webm")},
        )
        self.assertEqual(up3.status_code, 403)

        # Step 4: Whisper offset merge & Python stats calculation
        merged = whisper_service.merge_transcript_segments(
            [
                {"student_id": "STU02", "start_sec": 8.0, "end_sec": 18.0, "text": "Yes I agree with your point about solar cost."},
                {"student_id": "STU01", "start_sec": 1.5, "end_sec": 7.5, "text": "Solar energy romba useful for long term sustainability and jobs."},
                {"student_id": "STU01", "start_sec": 19.0, "end_sec": 24.0, "text": "Let us also consider battery storage."},
            ]
        )
        self.assertEqual([m["student_id"] for m in merged], ["STU01", "STU02", "STU01"])
        stats = whisper_service.compute_student_stats(["STU01", "STU02"], merged)
        self.assertEqual(stats["STU01"]["turns"], 2)
        self.assertEqual(stats["STU02"]["turns"], 1)
        self.assertEqual(stats["STU01"]["speaking_seconds"], 11.0)
        self.assertEqual(stats["STU02"]["speaking_seconds"], 10.0)
        self.assertIn(stats["STU01"]["participation_score"], [1, 2, 3, 4, 5])

        # Step 5: Gemini evaluation (mocked SDK call verifying schema & no real names sent)
        fake_ai = SessionEvaluationAI(
            evaluations=[
                StudentEvaluationAI(
                    student_id="STU01",
                    scores=GeminiScores(
                        content_relevance=4,
                        clarity_of_ideas=4,
                        listening_and_response=4,
                        leadership=4,
                    ),
                    evidence_quotes=GeminiEvidenceQuotes(
                        content_relevance="Solar energy romba useful",
                        clarity_of_ideas="long term sustainability and jobs",
                        listening_and_response="Let us also consider battery storage",
                        leadership="Let us also consider battery storage",
                    ),
                    strengths=["Clear focus on sustainability", "Guides discussion to storage"],
                    improvements=["Cite a local example", "Invite STU02 earlier"],
                    insufficient_data=False,
                ),
                StudentEvaluationAI(
                    student_id="STU02",
                    scores=GeminiScores(
                        content_relevance=3,
                        clarity_of_ideas=3,
                        listening_and_response=4,
                        leadership=2,
                    ),
                    evidence_quotes=GeminiEvidenceQuotes(
                        content_relevance="solar cost",
                        clarity_of_ideas="agree with your point",
                        listening_and_response="Yes I agree with your point",
                        leadership="(no relevant speech)",
                    ),
                    strengths=["Listens actively to STU01", "Raises cost angle"],
                    improvements=["Elaborate further on cost", "Take initiative to add a new angle"],
                    insufficient_data=True,
                ),
            ]
        )

        mock_response = MagicMock()
        mock_response.parsed = fake_ai
        captured_calls = {}

        def fake_generate_content(**kwargs):
            captured_calls.update(kwargs)
            return mock_response

        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = fake_generate_content

        def fake_transcribe(file_path, start_offset_sec=0.0):
            if "STU01" in str(file_path):
                return [{"start_sec": start_offset_sec, "end_sec": start_offset_sec + 6.0, "text": "Solar energy romba useful for long term sustainability and jobs."}]
            return [{"start_sec": start_offset_sec, "end_sec": start_offset_sec + 10.0, "text": "Yes I agree with your point about solar cost."}]

        self._login("STAFF01")
        self.assertEqual(self.client.post(f"/api/sessions/{sid}/end").status_code, 200)

        with patch("app.main.transcribe_recording", side_effect=fake_transcribe), patch(
            "app.evaluator.genai.Client", return_value=mock_client
        ):
            eval_r = self.client.post(f"/api/sessions/{sid}/evaluate")
            self.assertEqual(eval_r.status_code, 200, eval_r.text)

        # BackgroundTasks in TestClient runs before returning; verify status completed
        st = self.client.get(f"/api/sessions/{sid}/eval-status").json()
        self.assertEqual(st["eval_status"], "completed", st)

        # Confirm real names were NOT sent to Gemini prompt
        prompt_sent = captured_calls["contents"]
        self.assertIn("STU01", prompt_sent)
        self.assertNotIn("Arjun Krishnan", prompt_sent)
        self.assertNotIn("Priya Dharshini", prompt_sent)

        # Confirm draft result is NOT visible to student yet
        self._login("STU01")
        self.assertEqual(self.client.get(f"/api/sessions/{sid}/my-result").status_code, 404)

        # Step 6: Staff review, edit final scores, and publish
        self._login("STAFF01")
        edit_r = self.client.put(
            f"/api/sessions/{sid}/evaluations/STU01",
            json={
                "final_scores": {
                    "content_relevance": 5,
                    "clarity_of_ideas": 4,
                    "listening_and_response": 4,
                    "leadership": 5,
                    "participation": 4,
                }
            },
        )
        self.assertEqual(edit_r.status_code, 200, edit_r.text)
        self.assertEqual(edit_r.json()["ai_scores"]["content_relevance"], 4)
        self.assertEqual(edit_r.json()["final_scores"]["content_relevance"], 5)

        pub_r = self.client.post(f"/api/sessions/{sid}/publish")
        self.assertEqual(pub_r.status_code, 200, pub_r.text)

        # Student sees own published result (with edited final score)
        self._login("STU01")
        res_r = self.client.get(f"/api/sessions/{sid}/my-result")
        self.assertEqual(res_r.status_code, 200, res_r.text)
        self.assertEqual(res_r.json()["final_scores"]["content_relevance"], 5)
        self.assertEqual(res_r.json()["status"], "published")

        # Unassigned student still blocked from result
        self._login("STU03")
        self.assertEqual(self.client.get(f"/api/sessions/{sid}/my-result").status_code, 403)


if __name__ == "__main__":
    unittest.main()
