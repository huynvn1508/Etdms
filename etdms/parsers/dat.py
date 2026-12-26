"""Parser cho .DAT: file văn bản cột cách nhau bởi khoảng trắng hoặc ký tự phân cách.
Định dạng nhị phân đặc thù: viết parser riêng và @register đuôi file tương ứng."""
import io

import pandas as pd

from . import ParsedTable, read_text, register, sniff_sep


@register("dat")
def parse_dat(path) -> ParsedTable:
    text, enc = read_text(path)
    lines = [l for l in text.splitlines() if l.strip()]
    comments = []
    while lines and lines[0].lstrip().startswith(("#", "//", ";")):
        comments.append(lines.pop(0).lstrip("#/; ").rstrip())
    head = "\n".join(lines[:50])
    # Xét dòng tiêu đề: dấu phẩy chỉ có trong phần số liệu là dấu thập phân (80,5), không phải phân cách
    if lines and any(d in lines[0] for d in (",", ";", "\t", "|")):
        sep = sniff_sep(head)
        df = pd.read_csv(io.StringIO("\n".join(lines)), sep=sep, dtype=str, skipinitialspace=True)
    else:
        sep = r"\s+"
        df = pd.read_csv(io.StringIO("\n".join(lines)), sep=sep, dtype=str, engine="python")
    return ParsedTable(df=df, parser_name="", columns_raw=list(df.columns),
                       meta={"sep": sep, "encoding": enc, "header_comments": comments})
