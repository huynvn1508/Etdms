"""Parser cho CSV / TXT có ký tự phân cách (, ; \\t |)."""
import io

import pandas as pd

from . import ParsedTable, read_text, register, sniff_sep


@register("csv", "txt", "tsv", "log")
def parse_delimited(path) -> ParsedTable:
    text, enc = read_text(path)
    lines = text.splitlines()
    # Bỏ các dòng chú thích/tiêu đề phụ đầu file (bắt đầu bằng # hoặc //), lưu vào meta
    comments = []
    while lines and lines[0].lstrip().startswith(("#", "//")):
        comments.append(lines.pop(0).lstrip("#/ ").rstrip())
    body = "\n".join(lines)
    sep = sniff_sep("\n".join(lines[:50]))
    # dtype=str: giữ nguyên số nguyên rất lớn, mã thiết bị có số 0 đầu...
    df = pd.read_csv(io.StringIO(body), sep=sep, header=0, dtype=str,
                     keep_default_na=False, na_values=["", "NA", "NaN", "nan", "NULL", "-"],
                     skipinitialspace=True, engine="python" if sep == "|" else "c")
    return ParsedTable(df=df, parser_name="", columns_raw=list(df.columns),
                       meta={"sep": sep, "encoding": enc, "header_comments": comments})
