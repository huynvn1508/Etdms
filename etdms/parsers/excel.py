"""Parser cho XLSX / XLS. Mặc định đọc sheet đầu; mỗi sheet có thể nhập riêng."""
import pandas as pd

from . import ParsedTable, register


@register("xlsx", "xlsm", "xls")
def parse_excel(path, sheet=0) -> ParsedTable:
    xls = pd.ExcelFile(path)
    sheet_name = xls.sheet_names[sheet] if isinstance(sheet, int) else sheet
    df = pd.read_excel(xls, sheet_name=sheet_name, header=0, dtype=str)
    return ParsedTable(df=df, parser_name="", columns_raw=list(df.columns),
                       meta={"sheet": sheet_name, "all_sheets": xls.sheet_names})
