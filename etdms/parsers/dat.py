"""Parser cho .DAT: file văn bản cột cách nhau bởi khoảng trắng hoặc ký tự phân cách.
Định dạng nhị phân đặc thù: viết parser riêng và @register đuôi file tương ứng."""
import io

import pandas as pd

from . import ParsedTable, decode_table, read_text, register, sniff_sep, split_lines


@register("dat")
def parse_dat(path) -> ParsedTable:
    text, enc = read_text(path)
    lines = [l for l in split_lines(text) if l.strip()]
    comments = []
    while lines and lines[0].lstrip().startswith(("#", "//", ";")):
        comments.append(lines.pop(0).lstrip("#/; "))
    head = "\n".join(lines[:50])
    # Xét dòng tiêu đề: dấu phẩy chỉ có trong phần số liệu là dấu thập phân (80,5), không phải phân cách
    if lines and any(d in lines[0] for d in (",", ";", "\t", "|")):
        sep = sniff_sep(head)
        df = pd.read_csv(io.StringIO("\n".join(lines)), sep=sep, dtype=str, skipinitialspace=True)
    else:
        sep = r"\s+"
        # Chỉ cắt ở dấu cách và tab: \\s còn khớp cả byte 0x85, 0xA0 trong cột không phải UTF-8
        df = pd.read_csv(io.StringIO("\n".join(x.strip(" \t") for x in lines)), sep=r"[ \t]+", dtype=str,
                         engine="python")
    df, comments, enc_meta, notes = decode_table(df, comments, enc)
    return ParsedTable(df=df, parser_name="", columns_raw=list(df.columns), notes=notes,
                       meta={"sep": sep, **enc_meta, "header_comments": [c.rstrip() for c in comments]})
