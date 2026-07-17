"""File-organization specialist that plans from a supplied file list only."""

from __future__ import annotations

from pathlib import PurePath

from .contracts import SpecialistRequest, SpecialistResult
from .text_processing import nonempty_lines

_CATEGORIES = {
    ".pdf": "documents", ".doc": "documents", ".docx": "documents", ".txt": "documents",
    ".png": "images", ".jpg": "images", ".jpeg": "images", ".gif": "images",
    ".py": "code", ".js": "code", ".ts": "code", ".json": "code",
    ".zip": "archives", ".rar": "archives", ".7z": "archives",
}


class FileOrganizationSpecialist:
    name = "file_organization"

    def can_handle(self, request: SpecialistRequest) -> bool:
        goal = request.goal.casefold()
        return any(word in goal for word in ("整理文件", "文件整理", "归档文件", "整理目录", "文件分类"))

    def execute(self, request: SpecialistRequest) -> SpecialistResult:
        files = nonempty_lines(request.text)
        if not files:
            raise ValueError("文件整理草稿需要用户粘贴文件名或文件路径列表。")
        proposals: list[str] = []
        unknown: list[str] = []
        for item in files[:30]:
            path = PurePath(item.strip("- "))
            extension = path.suffix.casefold()
            category = _CATEGORIES.get(extension)
            if category:
                proposals.append(f"{path.name} → {category}/{path.name}")
            else:
                unknown.append(path.name)
        return SpecialistResult(
            specialist=self.name,
            title=request.context.get("title", "文件整理预览"),
            summary="仅根据你粘贴的清单生成预览；没有扫描、移动、重命名或删除任何本地文件。",
            sections={
                "建议分类预览": proposals or ["未识别到可分类的文件扩展名。"],
                "待人工确认": unknown or ["无。"],
                "执行前确认": ["核对同名文件、目标目录和备份策略。", "移动、重命名、删除必须逐项展示并取得明确确认。"],
            },
            warnings=("文件名不等于文件内容；本次未读取文件内容或元数据。",),
            mode="draft",
        )
