import io
import os
import shutil
import sys
import tempfile
from unittest.mock import patch

import pymupdf

sys.path.insert(0, os.path.abspath("."))

from app import create_app


def make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def run_tests():
    tmp_dir = tempfile.mkdtemp(prefix="doctrace_ask_fix_")
    try:
        b1 = make_pdf_bytes("Total energy consumption in Q3 2026 was 1,248,600 kWh.")
        b2 = make_pdf_bytes("Chiller 2 was serviced on 22 August 2026.")

        app = create_app(
            {
                "STORAGE_BACKEND": "local",
                "UPLOAD_FOLDER": os.path.join(tmp_dir, "uploads"),
                "DATABASE_PATH": os.path.join(tmp_dir, "test.db"),
                "DATABASE_URL": None,
                "TESTING": True,
            }
        )
        client = app.test_client()

        r_up = client.post(
            "/upload",
            data={"pdfs": [(io.BytesIO(b1), "Energy.pdf"), (io.BytesIO(b2), "Maint.pdf")]},
        )
        assert r_up.status_code == 200

        # 1. Successful grounded answer (mocked LLM response with real retrieved chunk_id=1)
        mock_grounded = {
            "success": True,
            "sufficient_evidence": True,
            "answer": "In Q3 2026, total energy consumption was 1,248,600 kWh.",
            "citations": [
                {
                    "chunk_id": 1,
                    "filename": "Energy.pdf",
                    "page_number": 1,
                    "similarity_score": 0.412,
                    "excerpt": "Total energy consumption in Q3 2026 was 1,248,600 kWh.",
                }
            ],
            "model": "llama-3.3-70b-versatile",
            "error": None,
        }
        with patch("app.routes._LLM_SERVICE.generate_grounded_answer", return_value=mock_grounded):
            r_ok = client.post(
                "/ask",
                data={"chat_id": "1", "question": "What was the total energy consumption in Q3 2026?"},
            )
        assert r_ok.status_code == 200
        h_ok = r_ok.get_data(as_text=True)
        assert "1,248,600 kWh" in h_ok
        assert "badge-grounded" in h_ok
        assert "Verified Sources (1)" in h_ok
        assert "<strong>Page:</strong> 1" in h_ok
        assert 'id="typing-indicator" class="typing-indicator" hidden' in h_ok
        assert h_ok.count('class="msg-row ') == 2
        print("Test 1 (Successful grounded answer & citations): PASSED")

        # 2. Unanswerable question -> Insufficient Evidence persisted cleanly without calling LLM
        with patch("app.routes._LLM_SERVICE.generate_grounded_answer", side_effect=AssertionError("Should not call Groq")):
            r_insuf = client.post(
                "/ask",
                data={"chat_id": "1", "question": "What is the solar capacity?"},
            )
        assert r_insuf.status_code == 200
        h_insuf = r_insuf.get_data(as_text=True)
        assert "Insufficient Evidence" in h_insuf and "badge-insufficient" in h_insuf
        assert h_insuf.count('class="msg-row ') == 4
        print("Test 2 (Unanswerable question -> Insufficient Evidence): PASSED")

        # 3. Groq failure (llm_result["success"] == False) surfaces visible error banner & keeps question
        mock_err = {
            "success": False,
            "sufficient_evidence": False,
            "answer": "",
            "citations": [],
            "model": None,
            "error": "Groq API rate limit reached. Please wait a moment and try again.",
        }
        with patch("app.routes._LLM_SERVICE.generate_grounded_answer", return_value=mock_err):
            r_err = client.post(
                "/ask",
                data={"chat_id": "1", "question": "When was Chiller 2 serviced?"},
            )
        assert r_err.status_code == 200
        h_err = r_err.get_data(as_text=True)
        assert 'id="error-banner"' in h_err
        assert "Groq API rate limit reached. Please wait a moment and try again." in h_err
        assert "When was Chiller 2 serviced?</textarea>" in h_err
        assert h_err.count('class="msg-row ') == 4  # Failed attempt not saved as empty answer
        print("Test 3 (Groq failure surfaces error banner & preserves question): PASSED")

        # 4. Unexpected DB/backend failure surfaces clean 500 error banner
        with patch("app.routes.get_chunks_for_chat", side_effect=RuntimeError("Transient DB timeout")):
            r_500 = client.post(
                "/ask",
                data={"chat_id": "1", "question": "When was Chiller 2 serviced?"},
            )
        assert r_500.status_code == 500
        h_500 = r_500.get_data(as_text=True)
        assert 'id="error-banner"' in h_500
        assert "An unexpected error occurred while processing your question." in h_500
        print("Test 4 (Unexpected backend exception surfaces error banner): PASSED")

        print("ALL ASK FLOW TESTS PASSED!")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_tests()
