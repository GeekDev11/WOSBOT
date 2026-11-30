"""Ensure report images retain the original bundled artwork."""
import io

import pytest
from PIL import Image, ImageChops
from cogs.watercolor_cards import report_table_png, _art, _footer, W


@pytest.mark.parametrize("title", [
    "Troop Quality", "Power Rankings", "Player Profile", "Player History",
    "Alliance Overview", "Attendance Report", "Bear Trap Rankings",
    "Bear Hunt", "Minister Schedule",
])
def test_report_retains_painted_artwork(title):
    data = report_table_png(title, "Sample alliance",
        (("Player", 65, 420, "lm"), ("Value", 950, 400, "rm")),
        [("Example", "1,234,567"), ("سعد", "Unknown")], "Sample report")
    with Image.open(io.BytesIO(data)) as source:
        image = source.convert("RGB")
    assert image.width == W
    footer = _footer()
    assert ImageChops.difference(image.crop((0, image.height-footer.height, W, image.height)), footer).getbbox() is None
    assert ImageChops.difference(image.crop((0, 0, W, 100)), _art("overview").crop((0, 0, W, 100))).getbbox() is None


def test_report_maximum_and_empty():
    columns = (("Player", 65, 420, "lm"),)
    for rows in ([], [("Example",)] * 20):
        with Image.open(io.BytesIO(report_table_png("Report", "Alliance", columns, rows))) as image:
            image.verify()
    with pytest.raises(ValueError):
        report_table_png("Report", "Alliance", columns, [("Example",)] * 21)
