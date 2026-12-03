"""生成 Calibre LVS 可读取的 HCell 映射文件。"""

from pathlib import Path
from typing import Iterable, List, Tuple, Union


CellMapping = Union[str, Tuple[str, str], List[str]]


class HCellGenerator:
    """根据 cell 名称或 layout/source cell 名称对生成 HCell 文件内容。"""

    def __init__(self, cell_list: Iterable[CellMapping]):
        if isinstance(cell_list, (str, bytes)):
            raise TypeError("cell_list must be an iterable of names or name pairs")

        self._mappings: List[Tuple[str, str]] = []
        layout_to_source = {}
        for item in cell_list:
            if isinstance(item, str):
                layout_name = source_name = item
            elif isinstance(item, (tuple, list)) and len(item) == 2:
                layout_name, source_name = item
            else:
                raise TypeError(
                    "Each cell must be a name or a (layout_name, source_name) pair"
                )

            layout_name = self._validate_name(layout_name)
            source_name = self._validate_name(source_name)
            existing_source = layout_to_source.get(layout_name)
            if existing_source is not None:
                if existing_source != source_name:
                    raise ValueError(
                        "Layout cell {!r} maps to multiple source cells".format(
                            layout_name
                        )
                    )
                continue

            layout_to_source[layout_name] = source_name
            self._mappings.append((layout_name, source_name))

        if not self._mappings:
            raise ValueError("cell_list must contain at least one cell mapping")

    @staticmethod
    def _validate_name(name: object) -> str:
        if not isinstance(name, str):
            raise TypeError("Cell names must be strings")
        if (
            not name
            or name != name.strip()
            or any(character.isspace() for character in name)
            or "#" in name
        ):
            raise ValueError(
                "Cell names must be non-empty single tokens without '#': {!r}".format(
                    name
                )
            )
        return name

    def generate(self) -> str:
        """返回 Calibre LVS HCell 文件文本，每行依次为 layout 和 source cell。"""
        return "".join(
            "{} {}\n".format(layout_name, source_name)
            for layout_name, source_name in self._mappings
        )

    def write(self, output_path: Union[str, Path]) -> Path:
        """将生成内容写入 UTF-8 文件，并返回输出路径。"""
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.generate(), encoding="utf-8", newline="")
        return path