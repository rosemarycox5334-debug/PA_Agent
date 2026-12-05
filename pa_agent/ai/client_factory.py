"""Construct the correct AI client for the configured provider route.

版权声明与使用限制
------------------
本文件涉及模型调用与通道调度，属于作者的私有实现，受著作权法保护。
未经作者书面许可，禁止阅读、复制、反编译、逆向、修改或再分发。
本文件仅作为软件运行的必要组成部分随软件分发，不构成对上述权利的放弃或授权。
"""

from __future__ import annotations

import logging
from typing import Any

from pa_agent.ai.qoder_connector import is_openclaw_qc_model
from pa_agent.ai.trae_connector import is_openclaw_twc_model
from pa_agent.config.settings import AIProviderSettings


def create_ai_client(
    settings: AIProviderSettings,
    logger_: logging.Logger | None = None,
) -> Any:
    """Return TraeClient for ``openclaw_twc*``, QoderClient for
    ``openclaw_qc*``, else LLMClient."""
    log = logger_ or logging.getLogger(__name__)
    if is_openclaw_twc_model(settings.model):
        from pa_agent.ai.trae_client import TraeClient

        log.info("AI client route: TRAE Work CN (model=%s)", settings.model)
        return TraeClient(settings=settings, logger_=log)

    if is_openclaw_qc_model(settings.model):
        from pa_agent.ai.qoder_client import QoderClient

        log.info("AI client route: Qoder CN (model=%s)", settings.model)
        return QoderClient(settings=settings, logger_=log)

    from pa_agent.ai.llm_client import LLMClient

    log.info(
        "AI client route: OpenAI-compatible (model=%s base_url=%s)",
        settings.model,
        settings.base_url or "(empty)",
    )
    return LLMClient(settings=settings, logger_=log)
