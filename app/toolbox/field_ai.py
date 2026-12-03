from PySide6.QtWidgets import QSizePolicy
from qfluentwidgets import BodyLabel, CheckBox, LineEdit, MessageBoxBase, PasswordLineEdit, SubtitleLabel

from module.field_route_ai import DEFAULT_ENDPOINT, endpoint_url, protect_key, unprotect_key
from module.localization import tr


class FieldAiDialog(MessageBoxBase):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings if isinstance(settings, dict) else {}
        self.value = None
        self.viewLayout.addWidget(SubtitleLabel(tr("寻宝 AI 辅助"), self.widget))
        description = BodyLabel(tr("启用后，寻宝卡住时会把去除常见 UID 区域的游戏截图发送给所选服务。"), self.widget)
        description.setWordWrap(True)
        description.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        description.setMinimumHeight(description.heightForWidth(404))
        self.viewLayout.addWidget(description)
        self.enabled = CheckBox(tr("卡住时向云端 AI 请求路线建议"), self.widget)
        self.enabled.setChecked(self.settings.get("enabled") is True)
        self.move = CheckBox(tr("允许复核追踪标记后短距离移动一次"), self.widget)
        self.move.setChecked(self.settings.get("allow_move") is True)
        self.viewLayout.addWidget(self.enabled)
        self.viewLayout.addWidget(self.move)
        self.endpoint = LineEdit(self.widget)
        self.endpoint.setText(self.settings.get("endpoint") or DEFAULT_ENDPOINT)
        self.model = LineEdit(self.widget)
        self.model.setText(self.settings.get("model") or "")
        self.key = PasswordLineEdit(self.widget)
        self.key.setPlaceholderText(tr("留空沿用此服务已保存的密钥"))
        for label, field in ((tr("兼容 Chat Completions 的 HTTPS 接口"), self.endpoint),
                             (tr("支持图片输入的模型名"), self.model), (tr("API 密钥"), self.key)):
            self.viewLayout.addWidget(BodyLabel(label, self.widget))
            self.viewLayout.addWidget(field)
        self.hint = BodyLabel(self.widget)
        self.hint.setWordWrap(True)
        self.hint.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.hint.hide()
        self.viewLayout.addWidget(self.hint)
        self.yesButton.setText(tr("保存"))
        self.cancelButton.setText(tr("取消"))
        self.widget.setMinimumWidth(452)

    def validate(self):
        if not self.enabled.isChecked():
            self.value = dict(self.settings, enabled=False)
            return True
        try:
            endpoint = endpoint_url(self.endpoint.text())
            model = self.model.text().strip()
            if not model:
                raise ValueError("missing vision model")
            secret = self.key.text().strip()
            encrypted = protect_key(secret, endpoint) if secret else self.settings.get("key")
            if not encrypted or (not secret and not unprotect_key(encrypted, endpoint)):
                raise ValueError("missing API key")
        except (ValueError, TypeError):
            self.hint.setText(tr("请核对 HTTPS 接口、模型名和 API 密钥。更换服务时需重新填写密钥。"))
            self.hint.setMinimumHeight(self.hint.heightForWidth(404))
            self.hint.show()
            return False
        self.value = {"enabled": True, "allow_move": self.move.isChecked(), "endpoint": endpoint,
                      "model": model, "key": encrypted}
        return True
