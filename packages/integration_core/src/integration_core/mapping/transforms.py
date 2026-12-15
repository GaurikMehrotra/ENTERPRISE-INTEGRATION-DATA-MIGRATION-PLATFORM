"""Registry of explicitly registered, argument-validated transformation operations.

No ``eval``, no format-string attribute access, no user-supplied regular expressions:
every operation is a plain Python function registered by name with a Pydantic schema
for its arguments. Consumers add domain operations with :meth:`TransformRegistry.register`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class TransformError(ValueError):
    """Raised by an operation when the input cannot be converted. Message is operator-facing."""


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class TransformOp:
    name: str
    description: str
    args_model: type[BaseModel]
    fn: Callable[[Any, Any], Any]  # (value, validated_args) -> value
    category: str = "general"

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "args_schema": self.args_model.model_json_schema(),
        }


class TransformRegistry:
    def __init__(self) -> None:
        self._ops: dict[str, TransformOp] = {}

    def register(self, name: str, *, description: str, args: type[BaseModel] = NoArgs,
                 category: str = "general") -> Callable[[Callable[[Any, Any], Any]], Callable[[Any, Any], Any]]:
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,48}", name):
            raise ValueError(f"Invalid transform name {name!r}")

        def deco(fn: Callable[[Any, Any], Any]) -> Callable[[Any, Any], Any]:
            if name in self._ops:
                raise ValueError(f"Transform {name!r} already registered")
            self._ops[name] = TransformOp(name, description, args, fn, category)
            return fn

        return deco

    def get(self, name: str) -> TransformOp:
        try:
            return self._ops[name]
        except KeyError:
            raise TransformError(f"Unknown transformation '{name}'") from None

    def validate_args(self, name: str, args: dict[str, Any] | None) -> BaseModel:
        op = self.get(name)
        try:
            return op.args_model.model_validate(args or {})
        except ValidationError as exc:
            first = exc.errors(include_url=False)[0]
            raise TransformError(f"Invalid arguments for '{name}': {first['msg']}") from None

    def apply(self, name: str, value: Any, args: dict[str, Any] | None = None) -> Any:
        op = self.get(name)
        return op.fn(value, self.validate_args(name, args))

    def list(self) -> list[TransformOp]:
        return sorted(self._ops.values(), key=lambda o: (o.category, o.name))

    def copy(self) -> TransformRegistry:
        new = TransformRegistry()
        new._ops = dict(self._ops)
        return new


default_registry = TransformRegistry()
reg = default_registry.register


def _s(v: Any) -> str | None:
    return None if v is None else str(v)


# ---------------------------------------------------------------- string ops
@reg("trim", description="Remove leading/trailing whitespace", category="string")
def _trim(v: Any, a: NoArgs) -> Any:
    return v.strip() if isinstance(v, str) else v


@reg("collapse_whitespace", description="Trim and collapse internal runs of whitespace", category="string")
def _collapse(v: Any, a: NoArgs) -> Any:
    return " ".join(v.split()) if isinstance(v, str) else v


@reg("lowercase", description="Convert to lower case", category="string")
def _lower(v: Any, a: NoArgs) -> Any:
    return v.lower() if isinstance(v, str) else v


@reg("uppercase", description="Convert to upper case", category="string")
def _upper(v: Any, a: NoArgs) -> Any:
    return v.upper() if isinstance(v, str) else v


@reg("title_case", description="Convert to Title Case", category="string")
def _title(v: Any, a: NoArgs) -> Any:
    return v.title() if isinstance(v, str) else v


class ReplaceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    old: str = Field(min_length=1, max_length=100)
    new: str = Field(default="", max_length=100)


@reg("replace", description="Replace literal text (not a regex)", args=ReplaceArgs, category="string")
def _replace(v: Any, a: ReplaceArgs) -> Any:
    return v.replace(a.old, a.new) if isinstance(v, str) else v


@reg("digits_only", description="Keep only digits (and a leading +)", category="string")
def _digits(v: Any, a: NoArgs) -> Any:
    if v is None:
        return v
    s = str(v).strip()
    plus = s.startswith("+")
    d = re.sub(r"\D", "", s)
    return ("+" if plus else "") + d if d else None


class TruncateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    length: int = Field(ge=1, le=10000)


@reg("truncate", description="Cut text to a maximum length", args=TruncateArgs, category="string")
def _truncate(v: Any, a: TruncateArgs) -> Any:
    return v[: a.length] if isinstance(v, str) else v


class SplitArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    separator: str = Field(default=" ", min_length=1, max_length=10)
    index: int = Field(default=0, ge=-20, le=20)


@reg("split", description="Split text and take the part at index", args=SplitArgs, category="string")
def _split(v: Any, a: SplitArgs) -> Any:
    if not isinstance(v, str):
        return v
    parts = [p.strip() for p in v.split(a.separator)]
    try:
        return parts[a.index]
    except IndexError:
        return None


class TemplateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template: str = Field(min_length=1, max_length=200, description="Use {value} as the placeholder")


@reg("format", description="Insert the value into a text template ({value} placeholder)",
     args=TemplateArgs, category="string")
def _format(v: Any, a: TemplateArgs) -> Any:
    # Plain substitution: no str.format attribute/index access.
    return None if v is None else a.template.replace("{value}", str(v))


class MapValuesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mapping: dict[str, Any] = Field(max_length=500)
    case_insensitive: bool = True
    fallback: Literal["keep", "null", "error"] = "keep"


@reg("map_values", description="Translate code values via a lookup table", args=MapValuesArgs, category="string")
def _map_values(v: Any, a: MapValuesArgs) -> Any:
    if v is None:
        return v
    key = str(v).strip()
    table = {k.lower(): val for k, val in a.mapping.items()} if a.case_insensitive else a.mapping
    lk = key.lower() if a.case_insensitive else key
    if lk in table:
        return table[lk]
    if a.fallback == "null":
        return None
    if a.fallback == "error":
        raise TransformError(f"Value '{key[:40]}' has no mapping")
    return v


# ---------------------------------------------------------------- type conversion
@reg("to_string", description="Convert to text", category="type")
def _to_string(v: Any, a: NoArgs) -> Any:
    return _s(v)


@reg("to_integer", description="Convert to whole number", category="type")
def _to_int(v: Any, a: NoArgs) -> Any:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise TransformError("Boolean cannot be converted to integer")
    try:
        d = Decimal(str(v).strip().replace(",", ""))
    except InvalidOperation:
        raise TransformError(f"'{str(v)[:40]}' is not a number") from None
    if d != d.to_integral_value():
        raise TransformError(f"'{str(v)[:40]}' is not a whole number")
    return int(d)


class DecimalArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    places: int | None = Field(default=None, ge=0, le=10)
    as_string: bool = True


@reg("to_decimal", description="Convert to exact decimal (optionally rounded half-up)", args=DecimalArgs, category="type")
def _to_decimal(v: Any, a: DecimalArgs) -> Any:
    if v is None or v == "":
        return None
    s = str(v).strip().replace(",", "")
    for sym in ("$", "€", "£", "₹"):
        s = s.replace(sym, "")
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise TransformError(f"'{str(v)[:40]}' is not a decimal number") from None
    if not d.is_finite():
        raise TransformError("Decimal must be finite")
    if a.places is not None:
        d = d.quantize(Decimal(1).scaleb(-a.places), rounding=ROUND_HALF_UP)
    return str(d) if a.as_string else float(d)


@reg("to_float", description="Convert to floating-point number", category="type")
def _to_float(v: Any, a: NoArgs) -> Any:
    if v is None or v == "":
        return None
    try:
        return float(str(v).strip().replace(",", ""))
    except ValueError:
        raise TransformError(f"'{str(v)[:40]}' is not a number") from None


_TRUE = {"true", "t", "yes", "y", "1", "on", "active", "enabled"}
_FALSE = {"false", "f", "no", "n", "0", "off", "inactive", "disabled"}


@reg("to_boolean", description="Convert yes/no, true/false, 1/0 to boolean", category="type")
def _to_bool(v: Any, a: NoArgs) -> Any:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    raise TransformError(f"'{str(v)[:40]}' is not a recognised boolean")


_DEFAULT_DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y",
                         "%b %d %Y", "%d %b %Y", "%B %d, %Y", "%Y%m%d"]


class DateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    formats: list[str] = Field(default_factory=lambda: list(_DEFAULT_DATE_FORMATS), max_length=20)


def _parse_dt(v: Any, formats: list[str]) -> datetime:
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    s = str(v).strip()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        pass
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise TransformError(f"'{s[:40]}' is not a recognised date")


@reg("to_date", description="Normalise to ISO date (YYYY-MM-DD)", args=DateArgs, category="date")
def _to_date(v: Any, a: DateArgs) -> Any:
    if v is None or v == "":
        return None
    return _parse_dt(v, a.formats).date().isoformat()


class DateTimeArgs(DateArgs):
    assume_timezone: Literal["UTC"] = "UTC"


@reg("to_datetime", description="Normalise to ISO-8601 UTC timestamp", args=DateTimeArgs, category="date")
def _to_datetime(v: Any, a: DateTimeArgs) -> Any:
    if v is None or v == "":
        return None
    dt = _parse_dt(v, [*a.formats, "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M"])
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


# ---------------------------------------------------------------- misc
class DefaultArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: Any


@reg("default", description="Use a fixed value when the input is empty", args=DefaultArgs, category="general")
def _default(v: Any, a: DefaultArgs) -> Any:
    return a.value if v is None or (isinstance(v, str) and not v.strip()) else v


@reg("null_if_empty", description="Turn empty/whitespace text into null", category="general")
def _null_if_empty(v: Any, a: NoArgs) -> Any:
    return None if isinstance(v, str) and not v.strip() else v


class ConcatArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    separator: str = Field(default=" ", max_length=10)
    skip_empty: bool = True


@reg("concat", description="Join multiple source values (field must map several source paths)",
     args=ConcatArgs, category="string")
def _concat(v: Any, a: ConcatArgs) -> Any:
    values = v if isinstance(v, list) else [v]
    parts = [str(x).strip() for x in values if not (a.skip_empty and (x is None or str(x).strip() == ""))]
    return a.separator.join(parts) if parts else None


@reg("coalesce", description="First non-empty of multiple source values", category="general")
def _coalesce(v: Any, a: NoArgs) -> Any:
    values = v if isinstance(v, list) else [v]
    for x in values:
        if x is not None and not (isinstance(x, str) and not x.strip()):
            return x
    return None
