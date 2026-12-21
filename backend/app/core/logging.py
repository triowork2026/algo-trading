import json
import logging
import re

_SENSITIVE = re.compile(r"(?i)(token|secret|password|otp|authorization|api[_-]?key)(\"?\s*[:=]\s*\"?)([^\s\",}]+)")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        msg = _SENSITIVE.sub(r"\1\2***", record.getMessage())
        return json.dumps({"ts": self.formatTime(record), "level": record.levelname,
                           "logger": record.name, "msg": msg})


def configure_logging() -> None:
    h = logging.StreamHandler()
    h.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [h]
    root.setLevel(logging.INFO)
