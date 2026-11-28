"""为 Calibre 和 HuaDa Argus 生成可扩展的 DRC 规则。

表达式支持通过 ``AND``、``OR``、``NOT`` 和 ``XOR`` 组合层名称或 Layer 对象。
仅声明规则中实际引用的输入层；方言语法通过模板配置，以适配不同工具。
"""

from dataclasses import dataclass, field
import math
import re
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Union

from layouthub.common.layer import Layer


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _identifier(value: str) -> str:
    if not _IDENTIFIER.match(value):
        raise ValueError("Invalid DRC identifier: {!r}".format(value))
    return value


def _layer_name(value: Union[str, Layer]) -> str:
    if isinstance(value, str):
        return _identifier(value)
    if isinstance(value, Layer):
        name = value.name or "LAYER_{}_{}".format(
            value.layer_number, value.data_type
        )
        return _identifier(name)
    raise TypeError("Layer reference must be a name or common.Layer")


@dataclass(frozen=True)
class Expr:
    """由层名称、Layer 对象和其他表达式组成的层逻辑表达式。"""

    op: str
    args: tuple

    @property
    def references(self):
        refs = set()
        for arg in self.args:
            refs.update(
                arg.references if isinstance(arg, Expr) else {_layer_name(arg)}
            )
        return refs

    def render(self, dialect: str) -> str:
        operators = {
            "calibre": {"AND": "AND", "OR": "OR", "NOT": "NOT", "XOR": "XOR"},
            "argus": {"AND": "AND", "OR": "OR", "NOT": "NOT", "XOR": "XOR"},
        }
        try:
            token = operators[dialect][self.op]
        except KeyError:
            raise ValueError(
                "Unsupported expression/dialect: {} / {}".format(self.op, dialect)
            )
        values = [
            arg.render(dialect) if isinstance(arg, Expr) else _layer_name(arg)
            for arg in self.args
        ]
        if self.op == "NOT":
            return "NOT {}".format(values[0])
        return "({})".format((" {} ".format(token)).join(values))


def AND(*layers: Union[str, Layer, Expr]) -> Expr:
    return _expression("AND", layers)


def OR(*layers: Union[str, Layer, Expr]) -> Expr:
    return _expression("OR", layers)


def XOR(*layers: Union[str, Layer, Expr]) -> Expr:
    return _expression("XOR", layers)


def NOT(layer: Union[str, Layer, Expr]) -> Expr:
    return _expression("NOT", (layer,))


def _expression(op: str, args: Sequence[Union[str, Layer, Expr]]) -> Expr:
    if len(args) < (1 if op == "NOT" else 2) or (op == "NOT" and len(args) != 1):
        raise ValueError("{} has an invalid number of operands".format(op))
    for arg in args:
        if isinstance(arg, Expr):
            continue
        _layer_name(arg)
    return Expr(op, tuple(args))


LayerInput = Union[str, Layer]
ExpressionInput = Union[LayerInput, Expr]


@dataclass(frozen=True)
class Rule:
    name: str
    layer: ExpressionInput
    check: str = "width"
    value: Optional[float] = None
    second_layer: Optional[ExpressionInput] = None
    custom: Optional[str] = None

    def __post_init__(self):
        _identifier(self.name)
        _validate_expression_input(self.layer)
        if self.second_layer is not None:
            _validate_expression_input(self.second_layer)
        if self.check not in ("width", "spacing", "area", "enclosure", "custom"):
            raise ValueError("Unsupported check: {}".format(self.check))
        if self.check == "custom" and not self.custom:
            raise ValueError("Custom checks require a custom statement")
        if self.check != "custom" and self.value is None:
            raise ValueError("{} checks require a numeric value".format(self.check))
        if self.check in ("spacing", "enclosure") and self.second_layer is None:
            raise ValueError("{} checks require a second layer".format(self.check))
        if self.value is not None and (
            isinstance(self.value, bool)
            or not isinstance(self.value, (int, float))
            or not math.isfinite(self.value)
            or self.value <= 0
        ):
            raise ValueError("Rule value must be a positive finite number")


def _validate_expression_input(value: ExpressionInput) -> None:
    if isinstance(value, Expr):
        return
    _layer_name(value)


def _iter_layer_objects(value):
    if isinstance(value, Layer):
        yield value
    elif isinstance(value, Expr):
        for arg in value.args:
            yield from _iter_layer_objects(arg)


@dataclass
class Dialect:
    layer_definition: str
    derived_layer: str
    check_templates: Mapping[str, str]
    gds_output: str
    layout_path: str = 'LAYOUT PATH "{gds_path}"'
    layout_primary: str = 'LAYOUT PRIMARY "{top_cell}"'
    layout_system: str = "LAYOUT SYSTEM {layout_system}"
    precision: str = "PRECISION {precision}"


_DIALECTS = {
    "calibre": Dialect(
        layer_definition="LAYER {name} {number} {datatype}",
        derived_layer="{name} = {expression}",
        check_templates={
            "width": "DRC CHECK {name} {layer} < {value}",
            "spacing": "DRC CHECK {name} {layer} {second_layer} < {value}",
            "area": "DRC CHECK {name} {layer} AREA < {value}",
            "enclosure": "DRC CHECK {name} {second_layer} ENCLOSE {layer} < {value}",
            "custom": "{custom}",
        },
        gds_output="LAYOUT WRITE GDSII {path} {layer}",
        layout_path='LAYOUT PATH "{gds_path}"',
        layout_primary='LAYOUT PRIMARY "{top_cell}"',
        layout_system="LAYOUT SYSTEM {layout_system}",
        precision="PRECISION {precision}",
    ),
    "argus": Dialect(
        layer_definition="LAYER {name} = ({number}, {datatype});",
        derived_layer="{name} = {expression};",
        check_templates={
            "width": "CHECK {name}: WIDTH {layer} < {value};",
            "spacing": "CHECK {name}: SPACING {layer} {second_layer} < {value};",
            "area": "CHECK {name}: AREA {layer} < {value};",
            "enclosure": "CHECK {name}: ENCLOSURE {second_layer} {layer} < {value};",
            "custom": "{custom}",
        },
        gds_output="WRITE GDS {path} LAYER {layer};",
        layout_path='LAYOUT PATH "{gds_path}";',
        layout_primary='LAYOUT PRIMARY "{top_cell}";',
        layout_system="LAYOUT SYSTEM {layout_system};",
        precision="PRECISION {precision};",
    ),
}


@dataclass
class DRCGenerator:
    dialect: str = "calibre"
    layers: Dict[str, Layer] = field(default_factory=dict)
    rules: List[Rule] = field(default_factory=list)
    derived_layers: Dict[str, Expr] = field(default_factory=dict)
    gds_outputs: Dict[str, str] = field(default_factory=dict)
    templates: Optional[Dialect] = None
    gds_path: Optional[Union[str, Path]] = None
    top_cell: Optional[str] = None
    precision: Optional[Union[int, float]] = None
    layout_system: str = "GDSII"

    def __post_init__(self):
        self.dialect = self.dialect.lower()
        if self.dialect not in _DIALECTS and self.templates is None:
            raise ValueError("Dialect must be 'calibre' or 'argus'")

    def add_layer(
        self,
        name: Union[str, Layer],
        number: Optional[int] = None,
        datatype: int = 0,
    ) -> "DRCGenerator":
        if isinstance(name, Layer):
            if number is not None:
                raise ValueError("Do not pass a layer number with a Layer object")
            layer_object = name
        elif isinstance(name, str):
            if number is None:
                raise ValueError("A layer number is required when layer is a name")
            layer_object = Layer(
                layer_number=number,
                data_type=datatype,
                name=name,
            )
        else:
            raise TypeError("layer must be a name or common.Layer")
        self._register_layer_object(layer_object)
        return self

    def _register_layer_object(self, layer: Layer) -> str:
        if (
            isinstance(layer.layer_number, bool)
            or not isinstance(layer.layer_number, int)
            or layer.layer_number < 0
            or isinstance(layer.data_type, bool)
            or not isinstance(layer.data_type, int)
            or layer.data_type < 0
        ):
            raise ValueError("Layer number and datatype must be non-negative integers")
        name = _layer_name(layer)
        if name in self.derived_layers:
            raise ValueError("Layer conflicts with derived layer: {}".format(name))
        existing = self.layers.get(name)
        if existing and (
            existing.layer_number != layer.layer_number
            or existing.data_type != layer.data_type
        ):
            raise ValueError("Layer is already defined: {}".format(name))
        if existing is None:
            self.layers[name] = layer
        return name

    def _register_layer_references(self, value: Optional[ExpressionInput]) -> None:
        if value is not None:
            for layer in _iter_layer_objects(value):
                self._register_layer_object(layer)

    def add_derived_layer(
        self, name: str, expression: Expr
    ) -> "DRCGenerator":
        _identifier(name)
        if not isinstance(expression, Expr):
            raise TypeError("expression must be an Expr")
        if name in self.layers:
            raise ValueError("Derived layer conflicts with input layer: {}".format(name))
        self._register_layer_references(expression)
        self.derived_layers[name] = expression
        return self

    def add_rule(self, rule: Rule) -> "DRCGenerator":
        if not isinstance(rule, Rule):
            raise TypeError("rule must be a Rule")
        self._register_layer_references(rule.layer)
        self._register_layer_references(rule.second_layer)
        self.rules.append(rule)
        return self

    def output_to_gds(
        self, layer: Union[str, Layer], path: Union[str, Path]
    ) -> "DRCGenerator":
        if isinstance(layer, Layer):
            layer_name = self._register_layer_object(layer)
        else:
            layer_name = _layer_name(layer)
        output_path = str(path)
        if not output_path or "\n" in output_path or "\r" in output_path:
            raise ValueError("GDS output path must be a non-empty single-line string")
        self.gds_outputs[layer_name] = output_path
        return self

    def _dialect(self) -> Dialect:
        return self.templates or _DIALECTS[self.dialect]

    @staticmethod
    def _refs(value: Optional[ExpressionInput]) -> set:
        if value is None:
            return set()
        return value.references if isinstance(value, Expr) else {_layer_name(value)}

    def _layout_lines(self, dialect: Dialect) -> List[str]:
        if self.gds_path is None or not str(self.gds_path).strip():
            raise ValueError("gds_path is required to generate DRC rules")
        if (
            not isinstance(self.top_cell, str)
            or not self.top_cell.strip()
        ):
            raise ValueError("top_cell is required to generate DRC rules")
        if (
            isinstance(self.precision, bool)
            or not isinstance(self.precision, (int, float))
            or not math.isfinite(self.precision)
            or self.precision <= 0
        ):
            raise ValueError("precision must be a positive finite DRC precision value")
        if not isinstance(self.layout_system, str):
            raise ValueError("layout_system must be a string")
        layout_system = _identifier(self.layout_system)

        gds_path = str(self.gds_path)
        for field_name, value in (("gds_path", gds_path), ("top_cell", self.top_cell)):
            if any(character in value for character in ('"', "\n", "\r")):
                raise ValueError(
                    "{} cannot contain quotes or line breaks".format(field_name)
                )
        return [
            dialect.layout_path.format(gds_path=gds_path),
            dialect.layout_primary.format(top_cell=self.top_cell),
            dialect.layout_system.format(layout_system=layout_system),
            dialect.precision.format(precision=self.precision),
        ]

    def generate(self) -> str:
        dialect = self._dialect()
        referenced = set(self.gds_outputs)
        for expression in self.derived_layers.values():
            referenced.update(expression.references)
        for rule in self.rules:
            referenced.update(self._refs(rule.layer))
            referenced.update(self._refs(rule.second_layer))

        # 递归补齐派生层依赖，确保输入层和上游派生层都被声明。
        pending = list(referenced)
        while pending:
            name = pending.pop()
            expression = self.derived_layers.get(name)
            if expression:
                for dependency in expression.references:
                    if dependency not in referenced:
                        referenced.add(dependency)
                        pending.append(dependency)
        missing = referenced.difference(self.layers).difference(self.derived_layers)
        if missing:
            raise ValueError("Undefined layer(s): {}".format(", ".join(sorted(missing))))

        lines = ["# Generated {} DRC rules".format(self.dialect)]
        lines.extend(self._layout_lines(dialect))
        for name in sorted(referenced.intersection(self.layers)):
            layer = self.layers[name]
            lines.append(
                dialect.layer_definition.format(
                    name=name,
                    number=layer.layer_number,
                    datatype=layer.data_type,
                )
            )

        emitted = set()

        def emit_derived(name: str) -> None:
            if name in emitted:
                return
            expression = self.derived_layers[name]
            for dependency in sorted(expression.references):
                if dependency in self.derived_layers:
                    emit_derived(dependency)
            lines.append(
                dialect.derived_layer.format(
                    name=name,
                    expression=expression.render(self.dialect),
                )
            )
            emitted.add(name)

        for name in sorted(referenced.intersection(self.derived_layers)):
            emit_derived(name)

        def render_layer(value: ExpressionInput) -> str:
            return (
                value.render(self.dialect)
                if isinstance(value, Expr)
                else _layer_name(value)
            )

        for rule in self.rules:
            template = dialect.check_templates[rule.check]
            lines.append(
                template.format(
                    name=rule.name,
                    layer=render_layer(rule.layer),
                    second_layer=(
                        render_layer(rule.second_layer)
                        if rule.second_layer is not None
                        else ""
                    ),
                    value=rule.value,
                    custom=rule.custom or "",
                )
            )
        for layer, path in self.gds_outputs.items():
            lines.append(
                dialect.gds_output.format(path=path, layer=_identifier(layer))
            )
        return "\n".join(lines) + "\n"


__all__ = [
    "AND",
    "OR",
    "XOR",
    "NOT",
    "Expr",
    "Layer",
    "Rule",
    "Dialect",
    "DRCGenerator",
]
