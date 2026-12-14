"""Table-aware chunking with repeated headers and row boundaries."""

from __future__ import annotations

from document_service.chunking.base import DocumentChunk, estimate_tokens
from document_service.intelligence.canonical.document import CanonicalDocument
from document_service.intelligence.canonical.elements import ElementType


def merged_has_content(merged: list[str]) -> bool:
    return any(value for value in merged)


class TabularChunker:
    def __init__(self, max_tokens: int = 700, max_rows: int = 25) -> None:
        self.max_tokens = max_tokens
        self.max_rows = max_rows

    def chunk_document(self, document: CanonicalDocument) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []
        for element in document.elements:
            if element.element_type != ElementType.TABLE or not element.table_data:
                continue
            chunks.extend(self.chunk_table(element.table_data, {
                "document_id": document.document_id,
                "version_id": document.version_id,
                "element_id": element.element_id,
                "source_pages": element.page_numbers,
                "table_label": element.label,
                # CSV-fallback tables carry their own engine; others default
                # to this document's actual parser.
                "extraction": element.metadata.get("extraction") or {"engine": document.parser_name or "docling"},
            }))
        return chunks

    def chunk_table(self, table_data: dict, metadata: dict | None = None) -> list[DocumentChunk]:
        cells = table_data.get("cells", [])
        rows_count = int(table_data.get("num_rows", 0) or 0)
        cols_count = int(table_data.get("num_cols", 0) or 0)
        if not cells or rows_count <= 0 or cols_count <= 0:
            return []

        # Small tables alone often fall below the pipeline's min-chunk noise
        # floor (MIN_CHUNK_CHARS), silently vanishing from the index. Prefix
        # every rendered chunk with the table's heading path and any lead-in
        # paragraph the structural chunker merged in, so context travels with
        # the rows and short tables stay searchable.
        meta = metadata or {}
        prefix_parts: list[str] = []
        if meta.get("heading_path"):
            prefix_parts.append("Table: " + " > ".join(meta["heading_path"]))
        if meta.get("table_context"):
            prefix_parts.append(str(meta["table_context"]))
        prefix = "\n".join(prefix_parts)

        grid = [["" for _ in range(cols_count)] for _ in range(rows_count)]
        header_row_set: set[int] = set()
        for cell in cells:
            row = cell.get("row")
            col = cell.get("column")
            if row is None or col is None:
                continue
            try:
                row, col = int(row), int(col)
            except (TypeError, ValueError):
                continue
            if not (0 <= row < rows_count and 0 <= col < cols_count):
                continue
            if cell.get("column_header"):
                header_row_set.add(row)
            value = str(cell.get("text", ""))
            # Forward-fill rowspan/colspan so spanned values render in every
            # covered row instead of leaving blanks.
            try:
                row_span = max(1, int(cell.get("row_span", 1) or 1))
                col_span = max(1, int(cell.get("col_span", 1) or 1))
            except (TypeError, ValueError):
                row_span = col_span = 1
            for r in range(row, min(row + row_span, rows_count)):
                for c in range(col, min(col + col_span, cols_count)):
                    if not grid[r][c]:
                        grid[r][c] = value

        header_rows = sorted(header_row_set)
        if header_rows:
            # Multi-row header support: merge the contiguous header block
            # starting at the first header row. Each column's label is the
            # "/"-joined non-empty values across the block ("Category / Q1").
            # Row/col spans were forward-filled into the grid above.
            first = min(header_rows)
            merged = [""] * cols_count
            block_end = first
            for i in range(first, rows_count):
                # A non-header row ends the block when the merged labels have
                # content OR the row itself carries data — otherwise an
                # all-empty flagged header row would swallow every data row
                # into the header block.
                if i not in header_rows and (merged_has_content(merged) or any(grid[i])):
                    break
                block_end = i
                for col in range(cols_count):
                    value = grid[i][col].strip()
                    if value and value not in merged[col]:
                        merged[col] = f"{merged[col]} / {value}".strip(" /") if merged[col] else value
            header = merged
            data_rows = [row for idx, row in enumerate(grid) if idx > block_end]
        else:
            header = grid[0]
            data_rows = [row for idx, row in enumerate(grid) if idx != 0]

        result: list[DocumentChunk] = []

        def emit(header: list[str], rows: list[list[str]], extra_meta: dict) -> DocumentChunk:
            text = self._render(header, rows)
            if prefix:
                text = f"{prefix}\n{text}"
            return DocumentChunk.create(text, "table", {**meta, **extra_meta})

        batch: list[list[str]] = []
        for row in data_rows:
            candidate = batch + [row]
            candidate_text = self._render(header, candidate)
            if batch and (len(candidate) > self.max_rows or estimate_tokens(candidate_text) > self.max_tokens):
                result.append(emit(header, batch, {"header_repeated": True, "row_count": len(batch)}))
                batch = [row]
            else:
                batch = candidate
        if batch:
            result.append(emit(header, batch, {"header_repeated": True, "row_count": len(batch)}))
        if not data_rows:
            result.append(emit(header, [], {"header_repeated": True, "row_count": 0}))
        return result

    @staticmethod
    def _render(header: list[str], rows: list[list[str]]) -> str:
        def clean(value: str) -> str:
            return str(value).replace("|", "\\|").replace("\n", " ").strip()
        lines = [" | ".join(clean(v) for v in header), " | ".join("---" for _ in header)]
        lines.extend(" | ".join(clean(v) for v in row) for row in rows)
        return "\n".join(lines)
