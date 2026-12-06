import json
from pathlib import Path

from .keys import mobile_for_sms


SMS_TEST_CONTACT = json.loads((Path(__file__).with_name("assets") / "sms-test-contact.json").read_text(encoding="utf-8"))


def with_test_recipient(rows: list[dict], test_row: dict) -> list[dict]:
    mobile = mobile_for_sms(test_row["mobile"])
    return [row for row in rows if mobile_for_sms(str(row["mobile"])) != mobile] + [test_row]
