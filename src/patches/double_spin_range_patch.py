"""扩展 ok-script 浮点配置控件的数值范围与精度。"""

from __future__ import annotations

_PATCH_INSTALLED = False
_CONTROL_DECIMALS = 6


def install_double_spin_range_patch():
    """让 float 配置的浮点输入框支持 6 位小数、负值与大数值。"""
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return
    try:
        from ok.ui.qt.tasks.config_editors import NumberEditor
        from ok.ui.qt.tasks.LabelAndDoubleSpinBox import LabelAndDoubleSpinBox
        from PySide6.QtCore import QSignalBlocker
        from PySide6.QtWidgets import QDoubleSpinBox
    except Exception:
        return

    orig_init = LabelAndDoubleSpinBox.__init__

    def patched_init(self, config_desc, config, key):
        orig_init(self, config_desc, config, key)
        # The legacy control is already connected. Match Kit's default float range.
        with QSignalBlocker(self.spin_box):
            self.spin_box.setDecimals(_CONTROL_DECIMALS)
            self.spin_box.setRange(-999999999.0, 999999999.0)
            self.update_value()

    LabelAndDoubleSpinBox.__init__ = patched_init

    orig_number_init = NumberEditor.__init__

    def patched_number_init(self, config_desc, config, key, config_type=None, decimals=0):
        target_decimals = decimals
        if decimals:
            type_info = config_type if isinstance(config_type, dict) else {}
            precision = type_info.get("decimals", _CONTROL_DECIMALS)
            if isinstance(precision, int) and precision > 0:
                target_decimals = precision
        # Kit applies the range and precision before wiring valueChanged to the config.
        orig_number_init(self, config_desc, config, key, config_type=config_type, decimals=target_decimals)

    orig_number_update = NumberEditor.update_value

    def patched_number_update(self):
        if not isinstance(self.spin_box.spin_box, QDoubleSpinBox):
            return orig_number_update(self)
        # Keep the inner valueChanged signal for Kit's +/- buttons, not the config binding.
        with QSignalBlocker(self.spin_box):
            self.spin_box.setValue(self.config.get(self.key))

    NumberEditor.__init__ = patched_number_init
    NumberEditor.update_value = patched_number_update
    _PATCH_INSTALLED = True
