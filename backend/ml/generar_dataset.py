"""Genera un conjunto de datos sintético de descripciones de mercancía -> fracción.

Las facturas reales de la agencia no pueden publicarse, así que el prototipo se
entrena con descripciones sintéticas construidas a partir de plantillas en
español e inglés, con marcas ficticias, números de parte, abreviaturas y errores
de captura frecuentes. La evaluación honesta se hace además contra
`casos_reales.csv` (redactados a mano, con otra redacción) y
`fuera_de_catalogo.csv` (mercancías que el modelo nunca vio).

Uso:  python -m ml.generar_dataset --n 140 --seed 7 --out ml/data/dataset.csv
"""
from __future__ import annotations

import argparse
import csv
import random
from pathlib import Path

MARCAS = ["Norvik", "Altura", "Kentaro", "Vexa", "Solmar", "Brisa", "Taurex", "Lumen",
          "Orvex", "Quimera", "Zentro", "Polar", "Medra", "Hexa", "Ciprés", "Nakama"]

# Por fracción: sustantivos (es/en), atributos y formatos de presentación.
PLANTILLAS: dict[str, dict[str, list[str]]] = {
    "8471.30.01": {
        "n": ["laptop", "computadora portátil", "notebook", "computadora portatil", "ultrabook",
              "notebook computer", "portable computer", "chromebook", "laptop computer"],
        "a": ['14"', '15.6"', "Intel Core i5", "Core i7", "Ryzen 7", "16GB RAM", "8GB RAM",
              "512GB SSD", "1TB SSD", "Windows 11", "pantalla FHD", "teclado en español",
              "with battery", "touchscreen", "13 pulgadas"],
    },
    "8517.13.01": {
        "n": ["smartphone", "teléfono celular inteligente", "teléfono móvil", "mobile phone",
              "cellular phone", "celular", "teléfono inteligente", "smart phone"],
        "a": ["128GB", "256GB", "5G", "4G LTE", "dual SIM", "Android", '6.5"', "8GB RAM",
              "cámara 50MP", "unlocked", "liberado", "con cargador", "OLED display"],
    },
    "8542.31.01": {
        "n": ["microprocesador", "microcontrolador", "circuito integrado procesador", "CPU chip",
              "microcontroller IC", "processor integrated circuit", "MCU", "SoC processor",
              "circuito integrado monolítico"],
        "a": ["32-bit", "ARM Cortex-M4", "8-bit", "QFN-48", "LQFP-64", "BGA", "en carrete",
              "tape and reel", "72MHz", "for PCB assembly", "para tarjeta electrónica"],
    },
    "8504.40.99": {
        "n": ["fuente de poder", "cargador", "adaptador de corriente", "power supply",
              "power adapter", "AC/DC adapter", "convertidor de voltaje", "inversor",
              "fuente conmutada", "switching power supply", "battery charger", "eliminador"],
        "a": ["65W", "12V 5A", "USB-C", "24V DC", "100-240V", "for laptop", "para LED",
              "uso industrial", "DIN rail", "con cable", "20W PD"],
    },
    "8536.50.99": {
        "n": ["interruptor", "switch eléctrico", "toggle switch", "push button switch",
              "botón pulsador", "interruptor de palanca", "conmutador", "microswitch",
              "limit switch", "interruptor de presión", "selector rotativo"],
        "a": ["250VAC", "10A", "SPDT", "DPDT", "para panel", "momentary", "panel mount",
              "IP65", "con terminal", "125V", "2 posiciones"],
    },
    "8544.42.99": {
        "n": ["arnés de cables", "wire harness", "cable con conectores", "cable assembly",
              "arnés eléctrico", "cable USB", "cable de alimentación", "power cord",
              "HDMI cable", "cable ensamblado", "extensión eléctrica"],
        "a": ["con conectores", "1.8m", "18AWG", "for automotive", "automotriz", "molex",
              "600V", "PVC jacket", "terminales crimpadas", "3 metros", "with plugs"],
    },
    "8708.30.99": {
        "n": ["balatas", "pastillas de freno", "brake pads", "disco de freno", "brake disc",
              "rotor de freno", "caliper de freno", "brake caliper", "tambor de freno",
              "zapatas de freno", "brake shoe", "cilindro maestro de freno"],
        "a": ["delanteras", "traseras", "front", "rear", "cerámicas", "ceramic",
              "para automóvil", "for passenger car", "semimetálicas", "ventilado"],
    },
    "8481.80.99": {
        "n": ["válvula", "valve", "válvula de bola", "ball valve", "válvula solenoide",
              "solenoid valve", "llave de paso", "grifo", "válvula check", "gate valve",
              "válvula de compuerta", "faucet"],
        "a": ['1/2"', '3/4"', "latón", "brass", "acero inoxidable", "stainless steel",
              "NPT", "24VDC", "para agua", "for gas", "PN16"],
    },
    "7318.15.99": {
        "n": ["tornillos", "screws", "pernos", "bolts", "tornillo hexagonal", "hex bolt",
              "tornillo allen", "socket head cap screw", "tornillo para máquina",
              "machine screw", "birlo", "espárrago roscado"],
        "a": ["M8x25", "M6x20", "acero al carbón", "carbon steel", "zincado", "zinc plated",
              "grado 8.8", "grade 5", "acero inoxidable", "galvanizado", '1/4"-20'],
    },
    "3923.21.01": {
        "n": ["bolsas de plástico", "plastic bags", "bolsa de polietileno", "polyethylene bag",
              "bolsa ziplock", "bolsas de basura", "poly bags", "bolsa con cierre",
              "costal de polietileno", "LDPE bags"],
        "a": ["transparente", "clear", "30x40 cm", "calibre 200", "100 piezas por paquete",
              "resellable", "con zipper", "biodegradable", "negra", "for packaging"],
    },
    "3926.90.99": {
        "n": ["pieza de plástico", "plastic part", "carcasa plástica", "plastic housing",
              "clip de plástico", "plastic clip", "tapa plástica", "soporte de plástico",
              "plastic bracket", "organizador plástico", "molded plastic component",
              "abrazadera plástica"],
        "a": ["inyectada", "injection molded", "ABS", "nylon", "polipropileno", "negro",
              "para ensamble", "for assembly", "PA66", "con logo"],
    },
    "4819.10.01": {
        "n": ["cajas de cartón", "corrugated boxes", "caja de cartón corrugado",
              "cardboard box", "shipping carton", "caja de embalaje", "corrugated carton",
              "cajas plegadizas corrugadas", "master carton"],
        "a": ["doble corrugado", "double wall", "40x30x20 cm", "kraft", "impresa",
              "printed", "para exportación", "single wall", "flauta C", "regular slotted"],
    },
    "9403.20.99": {
        "n": ["mueble metálico", "metal furniture", "anaquel metálico", "metal shelving",
              "archivero metálico", "metal filing cabinet", "estante de acero",
              "steel rack", "locker metálico", "escritorio de metal", "metal desk"],
        "a": ["5 niveles", "5 tiers", "acero pintado", "powder coated", "para oficina",
              "for warehouse", "desarmado", "knock down", "con cerradura", "gris"],
    },
    "6109.10.01": {
        "n": ["camiseta", "playera", "t-shirt", "tee shirt", "camiseta de algodón",
              "cotton t-shirt", "playera cuello redondo", "crew neck tee", "polo de punto"],
        "a": ["100% algodón", "100% cotton", "tejido de punto", "knitted", "manga corta",
              "short sleeve", "talla M", "para hombre", "for women", "estampada", "blanca"],
    },
    "6403.99.99": {
        "n": ["zapatos de piel", "leather shoes", "calzado de cuero", "botas de piel",
              "leather boots", "zapato de vestir", "dress shoes", "mocasines de cuero",
              "leather sneakers", "botín de piel"],
        "a": ["suela de hule", "rubber sole", "corte de cuero", "upper of leather",
              "para caballero", "for men", "talla 27", "negro", "café", "para dama"],
    },
    "3004.90.99": {
        "n": ["medicamento", "medicine", "tabletas", "tablets", "cápsulas", "capsules",
              "jarabe medicinal", "analgésico", "antibiotic", "paracetamol tablets",
              "ibuprofeno tabletas", "suspensión oral"],
        "a": ["500 mg", "dosificado", "dosage form", "caja con 20", "blister", "uso humano",
              "for retail sale", "para venta al por menor", "200 mg", "frasco 120 ml"],
    },
    "2204.21.04": {
        "n": ["vino tinto", "red wine", "vino blanco", "white wine", "vino de mesa",
              "table wine", "vino rosado", "wine bottle", "botella de vino", "cabernet sauvignon",
              "merlot", "chardonnay"],
        "a": ["750 ml", "botella de vidrio", "glass bottle", "13.5% vol", "reserva",
              "cosecha 2023", "vintage", "caja con 12", "case of 12", "D.O."],
    },
    "9031.80.99": {
        "n": ["instrumento de medición", "measuring instrument", "sensor de proximidad",
              "proximity sensor", "medidor de espesores", "thickness gauge", "calibrador de prueba",
              "test fixture", "sensor fotoeléctrico", "photoelectric sensor", "comparador óptico"],
        "a": ["industrial", "24VDC", "para línea de producción", "for quality control",
              "digital", "IP67", "NPN", "rango 0-10 mm", "con display", "inductivo"],
    },
    "8414.59.99": {
        "n": ["ventilador", "fan", "ventilador axial", "axial fan", "cooling fan",
              "ventilador de enfriamiento", "extractor de aire", "exhaust fan", "blower",
              "turbina de aire", "ventilador de pedestal"],
        "a": ["12V DC", "120mm", "80x80x25", "para gabinete", "for cabinet", "rodamiento de bolas",
              "ball bearing", "220V", "industrial", "bajo ruido"],
    },
    "8708.29.99": {
        "n": ["defensa", "bumper", "facia", "moldura de puerta", "door trim", "cofre",
              "hood panel", "salpicadera", "fender", "parrilla", "grille", "spoiler",
              "manija exterior de puerta"],
        "a": ["delantera", "trasera", "front", "rear", "para automóvil", "for car",
              "sin pintar", "unpainted", "OEM", "aftermarket", "lado izquierdo"],
    },
}

FORMATOS = [
    "{n} {a1}",
    "{n} {a1} {a2}",
    "{marca} {n} {a1}",
    "{n} {marca} modelo {pn} {a1} {a2}",
    "{N} {A1}",
    "{n}, {a1}, {a2}",
    "P/N {pn} {n} {a1}",
    "{n} {a1} {a2} {a3}",
    "{qty} {n} {a1}",
    "{n} ({a1}) {marca}",
]


def _typo(texto: str, rng: random.Random) -> str:
    """Introduce errores de captura típicos (acento perdido, letra faltante)."""
    if rng.random() < 0.5:
        texto = (texto.replace("á", "a").replace("é", "e").replace("í", "i")
                      .replace("ó", "o").replace("ú", "u"))
    if rng.random() < 0.3 and len(texto) > 8:
        i = rng.randrange(1, len(texto) - 1)
        texto = texto[:i] + texto[i + 1:]
    return texto


def generar(n_por_clase: int, seed: int) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    filas: list[tuple[str, str]] = []
    for fraccion, voc in PLANTILLAS.items():
        for _ in range(n_por_clase):
            a = rng.sample(voc["a"], k=3)
            n = rng.choice(voc["n"])
            texto = rng.choice(FORMATOS).format(
                n=n, N=n.upper(), a1=a[0], A1=a[0].upper(), a2=a[1], a3=a[2],
                marca=rng.choice(MARCAS), pn=f"{rng.choice('ABCKXZ')}{rng.randint(100, 9999)}",
                qty=f"{rng.randint(1, 500)} pzas",
            )
            if rng.random() < 0.25:
                texto = _typo(texto, rng)
            filas.append((texto, fraccion))
    rng.shuffle(filas)
    return filas


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=140, help="ejemplos por fracción")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=str(Path(__file__).parent / "data" / "dataset.csv"))
    args = ap.parse_args()
    filas = generar(args.n, args.seed)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["descripcion", "fraccion"])
        w.writerows(filas)
    print(f"{len(filas)} ejemplos escritos en {args.out}")


if __name__ == "__main__":
    main()
