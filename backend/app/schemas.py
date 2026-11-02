"""Contratos de la API (validación de entrada con Pydantic)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class _Base(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}


class ClasificarRequest(_Base):
    descripcion: str = Field(..., min_length=3, max_length=2000,
                             examples=["Laptop 14 pulgadas Intel Core i5 16GB RAM"])
    top_k: int = Field(3, ge=1, le=5)

    @field_validator("descripcion")
    @classmethod
    def _con_letras(cls, v: str) -> str:
        if not any(c.isalpha() for c in v):
            raise ValueError("La descripción debe contener al menos una letra")
        return v


class ExtraerRequest(_Base):
    texto: str = Field(..., min_length=10, max_length=200_000)


class PartidaFactura(_Base):
    secuencia: int = Field(..., ge=1, le=9999)
    descripcion: str = Field(..., min_length=1, max_length=2000)
    cantidad: float
    unidad: str | None = Field(None, max_length=20)
    precio_unitario: float
    importe: float


class Factura(_Base):
    numero_factura: str | None = Field(None, max_length=60)
    fecha: str | None = Field(None, max_length=40)
    proveedor: str | None = Field(None, max_length=200)
    comprador: str | None = Field(None, max_length=200)
    pais_origen: str | None = Field(None, max_length=30)
    incoterm: str | None = Field(None, max_length=10)
    moneda: str | None = Field(None, max_length=10)
    peso_bruto_kg: float | None = Field(None, ge=0)
    peso_neto_kg: float | None = Field(None, ge=0)
    total: float | None = None
    partidas: list[PartidaFactura] = Field(default_factory=list, max_length=500)
    calidad_extraccion: dict | None = None


class PartidaPedimento(_Base):
    secuencia: int = Field(..., ge=1, le=9999)
    fraccion: str = Field(..., min_length=8, max_length=12, examples=["8471.30.01"])
    nico: str | None = Field(None, max_length=2)
    descripcion: str | None = Field(None, max_length=2000)
    cantidad: float | None = None
    umt: str | None = Field(None, max_length=20)
    valor_usd: float | None = None
    permisos: list[str] = Field(default_factory=list, max_length=20)


class Pedimento(_Base):
    numero: str | None = Field(None, max_length=30)
    clave: str | None = Field("A1", max_length=3)
    incoterm: str | None = Field(None, max_length=10)
    pais_origen: str | None = Field(None, max_length=30)
    moneda: str | None = Field(None, max_length=10)
    tipo_cambio: float | None = None
    peso_bruto_kg: float | None = Field(None, ge=0)
    partidas: list[PartidaPedimento] = Field(..., min_length=1, max_length=500)


class ValidarRequest(_Base):
    factura: Factura
    pedimento: Pedimento


class PrevalidarRequest(_Base):
    texto_factura: str | None = Field(None, min_length=10, max_length=200_000)
    factura: Factura | None = None
    pedimento: Pedimento

    @model_validator(mode="after")
    def _una_fuente(self):
        if not self.texto_factura and not self.factura:
            raise ValueError("Envía 'texto_factura' o 'factura'")
        return self


class DecisionRequest(_Base):
    prevalidacion_id: str = Field(..., min_length=36, max_length=36)
    partida: int = Field(..., ge=1, le=9999)
    campo: str = Field("fraccion", max_length=40)
    valor_sugerido: str | None = Field(None, max_length=200)
    decision: Literal["aceptar", "corregir", "rechazar"]
    valor_final: str | None = Field(None, max_length=200)
    usuario: str = Field(..., min_length=2, max_length=60)
    comentario: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _corregir_requiere_valor(self):
        if self.decision == "corregir" and not self.valor_final:
            raise ValueError("Una corrección requiere 'valor_final'")
        return self
