"""إعداد التسجيل (logging): ملف سجل دوّار + إرسال الأخطاء غير المتوقعة للمسؤول على تلغرام."""
import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

import config

LOG_FORMAT = '%(asctime)s [%(levelname)s] %(name)s: %(message)s'
ALERT_MIN_GAP_SECONDS = 30       # أقل فاصل بين رسالتي تنبيه للمسؤول
ALERT_MAX_CHARS = 3500

_send_alert = None               # دالة (text) -> None تُسجَّل من bot.py
_alert_lock = threading.Lock()
_last_alert = 0.0
_suppressed = 0


def log_dir():
    return config.env_path('BOT_LOG_DIR', os.path.join(config.DATA_DIR, 'logs'))


class AdminAlertHandler(logging.Handler):
    """يرسل سجلات مستوى ERROR فما فوق للمسؤول (مع تحديد المعدل لتفادي الإغراق)."""

    def emit(self, record):
        global _last_alert, _suppressed
        if _send_alert is None or getattr(record, 'no_alert', False):
            return
        try:
            now = time.time()
            with _alert_lock:
                if now - _last_alert < ALERT_MIN_GAP_SECONDS:
                    _suppressed += 1
                    return
                _last_alert = now
                extra = _suppressed
                _suppressed = 0
            text = f"🚨 خطأ غير متوقع في البوت\n{record.name}: {record.getMessage()}"
            if record.exc_info:
                text += '\n' + self.format(record).split('\n', 1)[-1]
            if extra:
                text += f"\n(+{extra} أخطاء أخرى أُخفيت خلال الدقيقة الماضية، راجع ملف السجل)"
            _send_alert(text[-ALERT_MAX_CHARS:])
        except Exception:
            pass


def setup_logging():
    root = logging.getLogger()
    if getattr(root, '_botlog_ready', False):
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter(LOG_FORMAT)

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(fmt)
    root.addHandler(console)

    try:
        d = log_dir()
        os.makedirs(d, exist_ok=True)
        fh = RotatingFileHandler(os.path.join(d, 'bot.log'), maxBytes=2_000_000,
                                 backupCount=5, encoding='utf-8')
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError as e:
        root.warning('تعذر إنشاء ملف السجل: %s', e)

    ah = AdminAlertHandler(level=logging.ERROR)
    ah.setFormatter(fmt)
    root.addHandler(ah)

    logging.getLogger('TeleBot').setLevel(logging.WARNING)

    def _hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            return
        logging.getLogger('uncaught').error('استثناء غير ممسوك', exc_info=(exc_type, exc, tb))

    sys.excepthook = _hook
    threading.excepthook = lambda a: _hook(a.exc_type, a.exc_value, a.exc_traceback)
    root._botlog_ready = True


def set_alert_sender(fn):
    global _send_alert
    _send_alert = fn
