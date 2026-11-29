"""Catálogo de fracciones arancelarias usado por el prototipo.

IMPORTANTE: el catálogo es ILUSTRATIVO. Las subpartidas de 6 dígitos siguen el
Sistema Armonizado; los dígitos 7-8 y las regulaciones no arancelarias (RRNA)
son aproximaciones para fines académicos. Antes de cualquier uso real deben
verificarse contra la TIGIE/LIGIE vigente, sus NICO y el Anexo 2.2.1/2.4.1.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class Fraccion:
    codigo: str                 # Fracción arancelaria (8 dígitos con puntos)
    nico: str                   # Número de identificación comercial (2 dígitos)
    descripcion: str            # Texto corto de la tarifa
    umt: str                    # Unidad de medida de tarifa esperada
    sensible: bool = False      # Sector sensible: siempre pasa al glosador
    rrna: tuple[str, ...] = field(default_factory=tuple)  # Permisos/NOM que suelen exigirse

    def to_dict(self) -> dict:
        d = asdict(self)
        d["rrna"] = list(self.rrna)
        return d


CATALOGO: dict[str, Fraccion] = {f.codigo: f for f in [
    Fraccion("8471.30.01", "00", "Máquinas automáticas portátiles para tratamiento de datos (laptops)",
             "PIEZA", rrna=("NOM-019-SCFI-1998",)),
    Fraccion("8517.13.01", "00", "Teléfonos inteligentes (smartphones)",
             "PIEZA", rrna=("Certificado de homologación IFT",)),
    Fraccion("8542.31.01", "00", "Circuitos integrados: procesadores y controladores",
             "PIEZA"),
    Fraccion("8504.40.99", "00", "Convertidores estáticos (fuentes de poder, cargadores, adaptadores)",
             "PIEZA", rrna=("NOM-001-SCFI-2018",)),
    Fraccion("8536.50.99", "00", "Interruptores y conmutadores para tensión ≤ 1,000 V",
             "PIEZA"),
    Fraccion("8544.42.99", "00", "Conductores eléctricos con piezas de conexión, ≤ 1,000 V (cables, arneses)",
             "KILO"),
    Fraccion("8708.30.99", "00", "Frenos y servofrenos para vehículos; sus partes",
             "PIEZA"),
    Fraccion("8481.80.99", "00", "Válvulas y artículos de grifería",
             "PIEZA"),
    Fraccion("7318.15.99", "00", "Tornillos y pernos de hierro o acero",
             "KILO", rrna=("Aviso automático de importación de productos siderúrgicos",)),
    Fraccion("3923.21.01", "00", "Sacos y bolsas de polímeros de etileno",
             "KILO"),
    Fraccion("3926.90.99", "00", "Las demás manufacturas de plástico",
             "KILO"),
    Fraccion("4819.10.01", "00", "Cajas de papel o cartón corrugado",
             "KILO"),
    Fraccion("9403.20.99", "00", "Muebles de metal",
             "PIEZA"),
    Fraccion("6109.10.01", "00", "Camisetas (T-shirts) de punto, de algodón",
             "PIEZA", sensible=True, rrna=("NOM-004-SE-2021", "Padrón de Importadores Sectorial (textil)")),
    Fraccion("6403.99.99", "00", "Calzado con parte superior de cuero natural",
             "PAR", sensible=True, rrna=("NOM-020-SCFI-1997", "Padrón de Importadores Sectorial (calzado)")),
    Fraccion("3004.90.99", "00", "Medicamentos dosificados para uso terapéutico",
             "KILO", sensible=True, rrna=("Permiso sanitario de importación COFEPRIS",)),
    Fraccion("2204.21.04", "00", "Vino de uvas frescas en recipientes ≤ 2 L",
             "LITRO", sensible=True, rrna=("NOM-199-SCFI-2017", "Padrón de Importadores Sectorial (bebidas alcohólicas)")),
    Fraccion("9031.80.99", "00", "Instrumentos y aparatos de medida o control",
             "PIEZA"),
    Fraccion("8414.59.99", "00", "Ventiladores",
             "PIEZA"),
    Fraccion("8708.29.99", "00", "Partes y accesorios de carrocería para vehículos",
             "PIEZA"),
]}

UNIDADES_VALIDAS = {"PIEZA", "KILO", "PAR", "LITRO", "JUEGO", "METRO"}


def obtener(codigo: str) -> Fraccion | None:
    return CATALOGO.get(normalizar_fraccion(codigo))


def normalizar_fraccion(codigo: str) -> str:
    """Acepta '84713001' o '8471.30.01' y regresa '8471.30.01'."""
    digitos = "".join(ch for ch in str(codigo) if ch.isdigit())
    if len(digitos) != 8:
        return str(codigo).strip()
    return f"{digitos[:4]}.{digitos[4:6]}.{digitos[6:]}"
