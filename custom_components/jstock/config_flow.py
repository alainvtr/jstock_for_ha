"""Assistant de configuration de l'intégration JStock."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_PATH,
    CONF_PORTFOLIO,
    CONF_QUOTE_SOURCE,
    CONF_SCAN_INTERVAL,
    DEFAULT_PATH,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    QUOTE_SOURCE_JSTOCK,
    QUOTE_SOURCE_YAHOO,
)
from .jstock_parser import find_portfolio_folders


def _options_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_QUOTE_SOURCE,
                default=defaults.get(CONF_QUOTE_SOURCE, QUOTE_SOURCE_YAHOO),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[QUOTE_SOURCE_YAHOO, QUOTE_SOURCE_JSTOCK],
                    translation_key=CONF_QUOTE_SOURCE,
                )
            ),
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=1, max=1440, step=1, unit_of_measurement="min",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
        }
    )


class JStockConfigFlow(ConfigFlow, domain=DOMAIN):
    """Choix du dossier, puis du portefeuille s'il y en a plusieurs."""

    VERSION = 1

    def __init__(self) -> None:
        self._folders: dict[str, Path] = {}
        self._options: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._folders = await self.hass.async_add_executor_job(
                find_portfolio_folders, user_input[CONF_PATH]
            )
            self._options = {
                CONF_QUOTE_SOURCE: user_input[CONF_QUOTE_SOURCE],
                CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
            }
            if not await self.hass.async_add_executor_job(Path(user_input[CONF_PATH]).is_dir):
                errors[CONF_PATH] = "folder_not_found"
            elif not self._folders:
                errors[CONF_PATH] = "no_portfolio"
            elif len(self._folders) == 1:
                name = next(iter(self._folders))
                return await self._create(name)
            else:
                return await self.async_step_portfolio()

        schema = vol.Schema(
            {vol.Required(CONF_PATH, default=DEFAULT_PATH): str}
        ).extend(_options_schema(user_input or {}).schema)
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
            description_placeholders={"example": "/share/jstock/My Portfolio/buyportfolio.csv"},
        )

    async def async_step_portfolio(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return await self._create(user_input[CONF_PORTFOLIO])
        return self.async_show_form(
            step_id="portfolio",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PORTFOLIO): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=sorted(self._folders))
                    )
                }
            ),
        )

    async def _create(self, name: str) -> ConfigFlowResult:
        folder = str(self._folders[name])
        await self.async_set_unique_id(folder)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"JStock for HA – {name}",
            data={CONF_PATH: folder, CONF_PORTFOLIO: name},
            options=self._options,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return JStockOptionsFlow()


class JStockOptionsFlow(OptionsFlow):
    """Source des cours et fréquence de mise à jour."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            user_input[CONF_SCAN_INTERVAL] = int(user_input[CONF_SCAN_INTERVAL])
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init", data_schema=_options_schema(dict(self.config_entry.options))
        )
