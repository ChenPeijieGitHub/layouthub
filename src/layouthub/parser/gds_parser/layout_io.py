# lib/parser/gds_parser/layout_io.py
from collections import defaultdict
from copy import copy
from pathlib import Path
import re
from typing import List, Optional, Generator, Literal, Set, Tuple, Union
import gdstk

from layouthub.parser.base_parser import BaseParser
from .exceptions import LayoutIoError
from layouthub.common.logger import get_logger

logger = get_logger(__name__)
DMY_MATCH_LIST = ["FDY_", "BDY_", "FEOL_", "BEOL_"]


class LayoutIo(BaseParser):
    """
    版图文件读写一体化封装,基于gdstk
    支持:GDSII(.gds) / OASIS(.oas)
    能力:读取、查找cell、遍历、修改图形、新增cell、写出gds/oas
    上层拿到的cell对象统一
    """
    def __init__(self, file_path: Union[str, Path]):
        super().__init__(file_path)
        self._lib: Optional[gdstk.Library] = None
        self._format: Optional[Literal["gds", "oas"]] = None
        self._cells: dict[str, gdstk.Cell] = {}  # 记录cell名到cell对象的映射,用于快速查找
        self._ref_cell_recorder = defaultdict(set)  # 记录每个cell被哪些cell引用,用于删除cell时清理引用

    @property
    def format(self) -> Optional[Literal["gds", "oas"]]:
        """获取输入文件格式：'gds' / 'oas',不支持则返回None"""
        if self._format is None:
            suffix = self.file_path.suffix.lower()
            if suffix in (".gds", ".gdsii"):
                self._format = "gds"
            elif suffix in (".oas", ".oasis"):
                self._format = "oas"
        return self._format

    @property
    def ref_cell_recorder(self) -> dict:
        """获取cell引用记录字典,键为cell名,值为引用它的cell名集合"""
        if not self._ref_cell_recorder:
            for cell in self.lib.cells:
                for ref in cell.references:
                    self._ref_cell_recorder[ref.cell.name].add(cell.name)
        return self._ref_cell_recorder

    @property
    def cells(self) -> dict[str, gdstk.Cell]:
        """获取cell名到cell对象的映射字典"""
        if not self._cells:
            self._cells = {cell.name: cell for cell in self.lib.cells}
        return self._cells

    @property
    def lib(self) -> Optional[gdstk.Library]:
        if self._lib is None:
            self.parse()
        return self._lib
    
    def parse(self) -> "LayoutIo":
        try:
            logger.info(f"Start reading layout file: {self.file_path}")
            if self.format == "gds":
                self._lib = gdstk.read_gds(str(self.file_path))
            elif self.format == "oas":
                self._lib = gdstk.read_oas(str(self.file_path))
            else:
                raise LayoutIoError(f"Unsupported file format: {self.format}, only .gds/.oas")

            top_cells = self.lib.top_level()
            logger.info(f"Loaded success. Top cells: [{', '.join(c.name for c in top_cells)}]")
            return self
        except Exception as e:
            raise LayoutIoError(f"Failed to read {self.file_path}: {str(e)}") from e

    def get_top_cells(self) -> List[gdstk.Cell]:
        if self.lib is None:
            raise LayoutIoError("Library not parsed, call parse() first")
        return self.lib.top_level()

    def get_cell_by_name(self, cell_name: str) -> gdstk.Cell:
        cell = self.cells.get(cell_name)
        if cell is None:
            logger.warning(f"Cell '{cell_name}' not found in layout")
        return cell

    def find_cells_by_pattern(self, pattern: str) -> List[gdstk.Cell]:
        import re
        pat = re.compile(pattern)
        return [cell for cell in self.lib.cells if pat.search(cell.name)]

    def iterate_all_cells(self) -> Generator[gdstk.Cell, None, None]:
        for cell in self.lib.cells:
            yield cell

    def add_cell(self, cell: gdstk.Cell):
        self.lib.add(cell)
        self._cells[cell.name] = cell
        logger.debug(f"Add cell: {cell.name}")

    def remove_cell(self, cell_name: str, hierarchy: bool = True):
        cell = self.get_cell_by_name(cell_name)
        if cell is None:
            logger.warning(f"Cell '{cell_name}' not found, skip remove")
            return
        
        # 删除 cell 前，先清理引用它的 cell 中的引用
        ref_parent_cells = self.ref_cell_recorder.get(cell_name, set())
        for m_cell_name in ref_parent_cells:
            m_cell_obj = self.get_cell_by_name(m_cell_name)
            if m_cell_obj is None:
                logger.warning(f"Referenced cell '{m_cell_name}' not found, skip remove reference")
                continue
            to_remove = [ref for ref in m_cell_obj.references if ref.cell.name == cell_name]
            m_cell_obj.remove(*to_remove)

        # 从 library 中移除 cell
        self.lib.remove(cell)
        self._cells.pop(cell_name, None)
        self._ref_cell_recorder.pop(cell_name, None)
        logger.info(f"Removed cell '{cell_name}'")

        if hierarchy:
            all_children = cell.dependencies(True)
            for child in all_children:
                self.remove_cell(child.name, hierarchy=False)

    def flatten_by_rule(self, target_rule, reserve_rule) -> gdstk.Cell:
        target_pattern = "|".join(re.escape(item) for item in target_rule)
        reserve_pattern = "|".join(re.escape(item) for item in reserve_rule)
        target_cells = {cell for cell in self.lib.cells if re.search(target_pattern, cell.name)}
        if not target_cells:
            logger.info(f"No cell matched by {target_cells}")
            return None
        for target_cell in target_cells:
            if reserve_pattern:
                reserve_refs = {ref for ref in target_cell.references if re.search(reserve_pattern, ref.cell.name)}
            else:
                reserve_refs = set()
            flatten_refs = [ref for ref in target_cell.references if ref not in reserve_refs]
            labels_before = copy(target_cell.labels)
            target_cell.remove(*reserve_refs)
            target_cell.flatten()
            labels_to_remove = [label for label in target_cell.labels if label not in labels_before]
            target_cell.remove(*labels_to_remove)
            target_cell.add(*reserve_refs)
            for ref in flatten_refs:
                self.remove_cell(ref.cell.name, hierarchy=True)

    def remove_dummy_cells(
        self,
        match_list: Optional[List[str]] = None,
        dry_run: bool = False,
    ) -> None:
        """
        根据 cell 名称子串删除匹配的 cell、其所有子 cell 及指向它们的引用。
        :param match_list: cell 名称匹配子串列表，默认使用 DMY_MATCH_LIST
        :param dry_run: 是否仅统计、不执行删除
        """
        if match_list is None:
            match_list = DMY_MATCH_LIST
        if not match_list:
            logger.info("Empty cell match list, skip delete")
            return
        if any(not isinstance(item, str) or not item for item in match_list):
            raise LayoutIoError("Cell match patterns must be non-empty strings")

        # 将子串转义后合并成正则，按字面内容匹配 cell 名称。
        pattern = "|".join(re.escape(item) for item in match_list)
        targets = {cell for cell in self.lib.cells if re.search(pattern, cell.name)}
        if not targets:
            logger.info(f"No cell matched by {match_list}")
            return
        logger.info(f"Matched {len(targets)} target cells")

        # 沿 cell 引用遍历所有后代；集合可避免重复访问和循环引用。
        delete_cells = set()
        stack = list(targets)
        while stack:
            cell = stack.pop()
            if cell in delete_cells:
                continue
            delete_cells.add(cell)
            delete_cells.update(cell.dependencies(True))
        logger.info(f"Subtree total {len(delete_cells)} cells")

        if dry_run:
            logger.info("Dry run, skip delete")
            return

        # 清理引用
        left_cells = set(self.lib.cells) - delete_cells
        for cell in left_cells:
            refs_to_remove = [ref for ref in cell.references if ref.cell in delete_cells]
            cell.remove(*refs_to_remove)
        # 引用清理后，再从 library 中移除匹配 cell 及其所有子 cell
        self.lib.remove(*delete_cells)
        logger.info(f"Removed {len(delete_cells)} cells")

    def get_cell_pins(self, cell: gdstk.Cell, pin_layers: Set[Tuple[int, int]]) -> List[str]:
        return [label.text for label in cell.labels if (label.layer, label.texttype) in pin_layers]

    def save(self) -> None:
        """原地保存,按原文件后缀自动选择gds/oas格式"""
        logger.info(f"Overwrite save to {self.file_path}")
        if self.format == "gds":
            self.lib.write_gds(str(self.file_path))
        elif self.format == "oas":
            self.lib.write_oas(str(self.file_path))

    def save_as(self, out_path: Union[str, Path]) -> None:
        """另存为,自动根据输出文件名后缀选格式"""
        out_path = Path(out_path)
        out_suffix = out_path.suffix.lower()
        logger.info(f"Save layout to {out_path}")
        if out_suffix == ".gds":
            self.lib.write_gds(str(out_path))
        elif out_suffix == ".oas":
            self.lib.write_oas(str(out_path))
        else:
            raise LayoutIoError(f"Unsupported output suffix {out_suffix}")

    def close(self):
        if self.lib is not None:
            logger.debug("Release layout library resource")
            self.lib = None

    def __repr__(self):
        return f"<LayoutIo file={self.file_path} format={self.format} loaded={self.lib is not None}>"