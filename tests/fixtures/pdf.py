"""PDFs reais e pequenos para os testes (o carnê valida e consolida com pypdf)."""
import io

from reportlab.pdfgen import canvas


def pdf_minimo(*textos: str) -> bytes:
    """PDF válido com uma página por texto (padrão: uma página "boleto")."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for texto in (textos or ('boleto',)):
        c.drawString(72, 720, texto)
        c.showPage()
    c.save()
    return buf.getvalue()
