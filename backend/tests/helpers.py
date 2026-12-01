import io
import re
import zlib

from fpdf import FPDF
from google.genai.errors import ClientError
from langchain_google_genai._common import GoogleGenerativeAIError
from pypdf import PdfReader, PdfWriter

DIM = 768


def make_pdf(*pages: str) -> bytes:
    """One string per page; an empty string gives a page without text, like a scan."""
    pdf = FPDF()
    pdf.set_font("Helvetica", size=11)
    for text in pages:
        pdf.add_page()
        if text:
            pdf.multi_cell(0, 6, text)
    return bytes(pdf.output())


def encrypt(pdf: bytes, password: str) -> bytes:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf)))
    writer.encrypt(user_password=password, owner_password="owner", algorithm="AES-256")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def provider_error(code: int, details: str = "") -> Exception:
    """A provider failure as it really arrives: wrapped by the LangChain library."""
    try:
        try:
            raise ClientError(code, {"error": {"code": code, "message": details, "status": "X"}})
        except ClientError as error:
            raise GoogleGenerativeAIError("Error embedding content") from error
    except GoogleGenerativeAIError as wrapped:
        return wrapped


class FakeEmbeddings:
    """Texts that share words get similar vectors. Free and repeatable."""

    def __init__(self, errors: list[Exception] | None = None) -> None:
        self.errors = errors or []
        self.calls = 0

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return [self._vector(text) for text in texts]

    async def aembed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * DIM
        for word in re.findall(r"[a-z]+", text.lower()):
            vector[zlib.crc32(word.encode()) % DIM] += 1.0
        return vector if any(vector) else [1.0] * DIM
