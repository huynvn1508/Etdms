"""Parser cho CSV / TXT có ký tự phân cách (, ; \\t |)."""
import io

import pandas as pd

from . import ParsedTable, decode_table, read_text, register, sniff_sep, split_lines


@register("csv", "txt", "tsv", "log")
def parse_delimited(path) -> ParsedTable:
    text, enc = read_text(path)
    lines = split_lines(text)
    # Bỏ các dòng chú thích/tiêu đề phụ đầu file (bắt đầu bằng # hoặc //), lưu vào meta
    comments = []
    while lines and lines[0].lstrip().startswith(("#", "//")):
        comments.append(lines.pop(0).lstrip("#/ "))
    body = "\n".join(lines)
    sep = sniff_sep("\n".join(lines[:50]))
    # dtype=str: giữ nguyên số nguyên rất lớn, mã thiết bị có số 0 đầu...
    df = pd.read_csv(io.StringIO(body), sep=sep, header=0, dtype=str,
                     keep_default_na=False, na_values=["", "NA", "NaN", "nan", "NULL", "-"],
                     skipinitialspace=True, engine="python" if sep == "|" else "c")
    df, comments, enc_meta, notes = decode_table(df, comments, enc)
    return ParsedTable(df=df, parser_name="", columns_raw=list(df.columns), notes=notes,
                       meta={"sep": sep, **enc_meta, "header_comments": [c.rstrip() for c in comments]})
