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
    except Exception:
        return

    orig_init = LabelAndDoubleSpinBox.__init__

    def patched_init(self, config_desc, config, key):
        orig_init(self, config_desc, config, key)
        self.spin_box.setDecimals(_CONTROL_DECIMALS)
        self.spin_box.setRange(-99999999.0, 99999999.0)
        self.update_value()

    LabelAndDoubleSpinBox.__init__ = patched_init

    orig_number_init = NumberEditor.__init__

    def patched_number_init(self, config_desc, config, key, config_type=None, decimals=0):
        target_decimals = (
            _CONTROL_DECIMALS
            if decimals and not (isinstance(config_type, dict) and "decimals" in config_type)
            else decimals
        )
        orig_number_init(self, config_desc, config, key, config_type=config_type, decimals=target_decimals)
        if target_decimals:
            type_info = config_type if isinstance(config_type, dict) else {}
            low = type_info.get("min", -99999999.0)
            high = type_info.get("max", 99999999.0)
            self.spin_box.spin_box.setDecimals(target_decimals)
            self.spin_box.spin_box.setRange(low, high)
            self.update_value()

    NumberEditor.__init__ = patched_number_init
    _PATCH_INSTALLED = True
