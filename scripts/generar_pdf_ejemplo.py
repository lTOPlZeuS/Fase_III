"""Genera samples/factura_01_electronica.pdf a partir del .txt (requiere reportlab, solo para desarrollo)."""
import sys
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

origen = Path(sys.argv[1] if len(sys.argv) > 1 else "backend/samples/factura_01_electronica.txt")
destino = origen.with_suffix(".pdf")
c = canvas.Canvas(str(destino), pagesize=letter)
c.setFont("Courier", 8.5)
y = 750
for linea in origen.read_text(encoding="utf-8").splitlines():
    c.drawString(40, y, linea)
    y -= 13
c.save()
print(f"PDF generado: {destino}")
