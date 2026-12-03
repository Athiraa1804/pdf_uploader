import io
import json
import os
import shutil
import sys
import tempfile
import types
from unittest.mock import patch

import pymupdf

sys.path.insert(0, os.path.abspath("."))

from app import create_app
from app.database import get_messages_for_chat
from app.llm_service import STRICT_SYSTEM_PROMPT, SUMMARY_SYSTEM_PROMPT, GroqLLMService
from app.summarizer import is_summarization_request, sample_representative_chunks


def make_pdf_bytes(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        doc.new_page().insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _make_fake_groq_cls(response_payload: dict, recorded_calls: list[dict]):
    class FakeCompletions:
        def create(self, **kwargs):
            recorded_calls.append(kwargs)
            msg = types.SimpleNamespace(content=json.dumps(response_payload))
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

    class FakeModels:
        def list(self):
            return types.SimpleNamespace(
                data=[types.SimpleNamespace(id="llama-3.3-70b-versatile", active=True)]
            )

    class FakeGroq:
        def __init__(self, api_key=None, timeout=None):
            self.chat = types.SimpleNamespace(completions=FakeCompletions())
            self.models = FakeModels()

    return FakeGroq


def run_tests():
    # 1. Summary intent detection (positive cases)
    for q in (
        "Summarize the main points from both PDFs",
        "Summarize the key points across all uploaded documents.",
        "Give an overview of the uploaded PDFs.",
        "Summarize the uploaded documents.",
        "Provide a concise summary of these reports.",
    ):
        assert is_summarization_request(q) is True, f"Expected True for: {q}"
    print("Test 1 (Summary intent positive classification): PASSED")

    # 2. Factual-query & constrained-query safeguards (negative cases)
    for q in (
        "",
        "   ",
        "When was Chiller 2 serviced?",
        "What was the total energy consumption of the building in Q3 2026?",
        "Summarize Chiller 2 maintenance issues in Q4 2026",
        "Summarize the total energy cost for Q3 2026 across both PDFs",
        "Give an overview of MTR-SRV-01 faults",
        "What building do these documents cover?",
    ):
        assert is_summarization_request(q) is False, f"Expected False for: {q}"
    print("Test 2 (Factual-query classification safeguards): PASSED")

    # 3. Two-document round-robin sampling (preserves doc order, page/chunk order, no duplicates)
    two_doc_chunks = [
        {"chunk_id": 2, "document_id": 10, "filename": "A.pdf", "page_number": 2, "chunk_index": 2, "text": "A page 2"},
        {"chunk_id": 1, "document_id": 10, "filename": "A.pdf", "page_number": 1, "chunk_index": 1, "text": "A page 1"},
        {"chunk_id": 3, "document_id": 10, "filename": "A.pdf", "page_number": 3, "chunk_index": 3, "text": "A page 3"},
        {"chunk_id": 4, "document_id": 10, "filename": "A.pdf", "page_number": 4, "chunk_index": 4, "text": "A page 4"},
        {"chunk_id": 5, "document_id": 20, "filename": "B.pdf", "page_number": 1, "chunk_index": 1, "text": "B page 1"},
        {"chunk_id": 6, "document_id": 20, "filename": "B.pdf", "page_number": 2, "chunk_index": 2, "text": "B page 2"},
        {"chunk_id": 7, "document_id": 20, "filename": "B.pdf", "page_number": 3, "chunk_index": 3, "text": "B page 3"},
    ]
    sampled_2 = sample_representative_chunks(two_doc_chunks, max_chunks=6)
    assert [c["chunk_id"] for c in sampled_2] == [1, 5, 2, 6, 3, 7]
    assert len({c["chunk_id"] for c in sampled_2}) == 6
    print("Test 3 (Two-document round-robin sampling): PASSED")

    # 4. Three-document sampling (6-chunk budget covers 2 chunks per document)
    three_doc_chunks = [
        {"chunk_id": 1, "document_id": 1, "filename": "One.pdf", "page_number": 1, "chunk_index": 1, "text": "1-1"},
        {"chunk_id": 2, "document_id": 1, "filename": "One.pdf", "page_number": 2, "chunk_index": 2, "text": "1-2"},
        {"chunk_id": 3, "document_id": 2, "filename": "Two.pdf", "page_number": 1, "chunk_index": 1, "text": "2-1"},
        {"chunk_id": 4, "document_id": 2, "filename": "Two.pdf", "page_number": 2, "chunk_index": 2, "text": "2-2"},
        {"chunk_id": 5, "document_id": 3, "filename": "Three.pdf", "page_number": 1, "chunk_index": 1, "text": "3-1"},
        {"chunk_id": 6, "document_id": 3, "filename": "Three.pdf", "page_number": 2, "chunk_index": 2, "text": "3-2"},
        {"chunk_id": 7, "document_id": 3, "filename": "Three.pdf", "page_number": 3, "chunk_index": 3, "text": "3-3"},
    ]
    sampled_3 = sample_representative_chunks(three_doc_chunks, max_chunks=6)
    assert [c["chunk_id"] for c in sampled_3] == [1, 3, 5, 2, 4, 6]
    assert {c["filename"] for c in sampled_3} == {"One.pdf", "Two.pdf", "Three.pdf"}
    print("Test 4 (Three-document sampling): PASSED")

    # 5. Different document lengths (short 1-chunk doc + long 8-chunk doc)
    uneven_chunks = [
        {"chunk_id": 1, "document_id": 1, "filename": "Short.pdf", "page_number": 1, "chunk_index": 1, "text": "Short"},
    ] + [
        {"chunk_id": i, "document_id": 2, "filename": "Long.pdf", "page_number": i - 1, "chunk_index": i - 1, "text": f"Long p{i - 1}"}
        for i in range(2, 10)
    ]
    sampled_uneven = sample_representative_chunks(uneven_chunks, max_chunks=6)
    assert [c["chunk_id"] for c in sampled_uneven] == [1, 2, 3, 4, 5, 6]
    print("Test 5 (Different document lengths sampling): PASSED")

    # 6. Empty extracted text -> Insufficient Evidence without calling Groq
    assert sample_representative_chunks([{"chunk_id": 1, "document_id": 1, "filename": "Scan.pdf", "page_number": 1, "text": "   "}]) == []

    tmp_dir = tempfile.mkdtemp(prefix="doctrace_sum_")
    try:
        empty_app = create_app(
            {
                "STORAGE_BACKEND": "local",
                "UPLOAD_FOLDER": os.path.join(tmp_dir, "up_empty"),
                "DATABASE_PATH": os.path.join(tmp_dir, "empty.db"),
                "DATABASE_URL": None,
                "TESTING": True,
            }
        )
        c_empty = empty_app.test_client()
        b_blank = make_pdf_bytes(["   "])
        assert c_empty.post("/upload", data={"pdfs": [(io.BytesIO(b_blank), "ScanA.pdf"), (io.BytesIO(b_blank), "ScanB.pdf")]}).status_code == 200
        with patch("app.routes._LLM_SERVICE.generate_grounded_answer", side_effect=AssertionError("Must not call Groq on empty chunks")):
            r_empty = c_empty.post("/ask", data={"chat_id": "1", "question": "Summarize the main points from both PDFs"})
        assert r_empty.status_code == 200
        h_empty = r_empty.get_data(as_text=True)
        assert "Insufficient Evidence" in h_empty and "No searchable text chunks" in h_empty
        print("Test 6 (Empty extracted text -> Insufficient Evidence): PASSED")

        # 7, 8, 9, 10: End-to-end summary with mocked Groq, multi-PDF citations, DB persistence, and unsupported year rejection
        b_doc1 = make_pdf_bytes([
            "Marina Heights Maintenance Log 2026: Chiller 2 serviced on 22 August 2026.",
            "Main DB panel thermal scan on 18 September 2026 showed no defects.",
        ])
        b_doc2 = make_pdf_bytes([
            "Q3 2026 Energy Report: Total consumption was 1,248,600 kWh.",
            "HVAC system accounted for 58% of total building consumption in Q3 2026.",
        ])

        db_path = os.path.join(tmp_dir, "sum.db")
        app = create_app(
            {
                "STORAGE_BACKEND": "local",
                "UPLOAD_FOLDER": os.path.join(tmp_dir, "up_sum"),
                "DATABASE_PATH": db_path,
                "DATABASE_URL": None,
                "TESTING": True,
            }
        )
        client = app.test_client()
        assert client.post(
            "/upload",
            data={"pdfs": [(io.BytesIO(b_doc1), "MaintLog.pdf"), (io.BytesIO(b_doc2), "EnergyReport.pdf")]},
        ).status_code == 200

        # Chunks are round-robin: [chunk 1 (Maint p1), chunk 3 (Energy p1), chunk 2 (Maint p2), chunk 4 (Energy p2)]
        groq_calls = []
        ok_payload = {
            "sufficient_evidence": True,
            "answer": (
                "MaintLog.pdf records Chiller 2 servicing in August 2026 and a clean Main DB scan in September 2026. "
                "EnergyReport.pdf reports 1,248,600 kWh total consumption in Q3 2026 with HVAC at 58%. "
                "Together, the 2026 documents detail HVAC equipment maintenance alongside building energy demand."
            ),
            "supporting_chunk_ids": [1, 3, 2, 4],
        }
        fake_groq = _make_fake_groq_cls(ok_payload, groq_calls)

        with patch("app.llm_service.Groq", fake_groq), patch.object(
            GroqLLMService, "_get_api_key", return_value="mock-groq-key"
        ):
            r_sum = client.post(
                "/ask",
                data={"chat_id": "1", "question": "Summarize the main points from both PDFs"},
            )

        assert r_sum.status_code == 200
        h_sum = r_sum.get_data(as_text=True)
        assert "badge-grounded" in h_sum
        assert "Verified Sources (4)" in h_sum
        assert "MaintLog.pdf" in h_sum and "EnergyReport.pdf" in h_sum
        assert "<strong>Page:</strong> 1" in h_sum and "<strong>Page:</strong> 2" in h_sum

        # Verify summary prompt was used (not ordinary factual prompt)
        assert len(groq_calls) == 1
        sent_messages = groq_calls[0]["messages"]
        assert sent_messages[0]["content"] == SUMMARY_SYSTEM_PROMPT
        assert "REPRESENTATIVE PDF PASSAGES:" in sent_messages[1]["content"]
        assert "document=MaintLog.pdf" in sent_messages[1]["content"]
        assert "document=EnergyReport.pdf" in sent_messages[1]["content"]

        # Verify DB persistence & chat reopen
        msgs = get_messages_for_chat(db_path, 1)
        assert len(msgs) == 2
        assert msgs[0]["role"] == "user"
        assert msgs[1]["sufficient_evidence"] is True
        assert {c["filename"] for c in msgs[1]["citations"]} == {"MaintLog.pdf", "EnergyReport.pdf"}
        assert {(c["filename"], c["page_number"]) for c in msgs[1]["citations"]} == {
            ("MaintLog.pdf", 1),
            ("MaintLog.pdf", 2),
            ("EnergyReport.pdf", 1),
            ("EnergyReport.pdf", 2),
        }
        print("Test 7, 8, 10 (Mocked Groq summary, prompt, cross-PDF citations, DB persistence): PASSED")

        # 9. Unsupported year hallucination in summary is rejected by validate_answer()
        bad_year_payload = {
            "sufficient_evidence": True,
            "answer": "In 2025, MaintLog.pdf serviced Chiller 2 and EnergyReport.pdf logged 1,248,600 kWh.",
            "supporting_chunk_ids": [1, 3],
        }
        bad_calls = []
        fake_bad_groq = _make_fake_groq_cls(bad_year_payload, bad_calls)
        with patch("app.llm_service.Groq", fake_bad_groq), patch.object(
            GroqLLMService, "_get_api_key", return_value="mock-groq-key"
        ):
            r_bad = client.post(
                "/ask",
                data={"chat_id": "1", "question": "Give an overview of the uploaded PDFs."},
            )
        assert r_bad.status_code == 200
        h_bad = r_bad.get_data(as_text=True)
        assert "Insufficient Evidence" in h_bad and "unsupported year(s): 2025" in h_bad
        print("Test 9 (Unsupported year rejected in summary mode): PASSED")

        # Verify factual prompt remains STRICT_SYSTEM_PROMPT on normal query
        factual_calls = []
        factual_payload = {
            "sufficient_evidence": True,
            "answer": "Total Q3 2026 energy consumption was 1,248,600 kWh.",
            "supporting_chunk_ids": [3],
        }
        with patch("app.llm_service.Groq", _make_fake_groq_cls(factual_payload, factual_calls)), patch.object(
            GroqLLMService, "_get_api_key", return_value="mock-groq-key"
        ):
            r_fact = client.post(
                "/ask",
                data={"chat_id": "1", "question": "What was the total energy consumption in Q3 2026?"},
            )
        assert r_fact.status_code == 200
        assert factual_calls[0]["messages"][0]["content"] == STRICT_SYSTEM_PROMPT
        print("Test 10b (Factual Q&A uses STRICT_SYSTEM_PROMPT unchanged): PASSED")

        print("ALL SUMMARIZATION TESTS PASSED!")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_tests()
