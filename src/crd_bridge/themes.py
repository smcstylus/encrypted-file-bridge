# SMCstylus CRD Bridge – colour variants of the four themes.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import re


THEME_LABELS = {
    "dark_matte": "Dark mate",
    "dark": "Dark",
    "blue": "Blue",
    "blue_light": "Blue light",
}

# Each existing Blue color maps to (Dark mate, Dark, Blue light).
_COLOR_VARIANTS = {
    # Canvas, panels, inputs and muted surfaces.
    "#061421": ("#212429", "#111111", "#dceaf0"),
    "#0b1d2e": ("#34373c", "#1b1b1b", "#eef5f8"),
    "#0e2336": ("#292931", "#232323", "#ffffff"),
    "#112b41": ("#3a3b40", "#292929", "#eaf2fb"),
    "#0a1926": ("#27272e", "#202020", "#e4ebf1"),
    "#0a1a29": ("#292931", "#202020", "#f7fbfd"),
    "#0d2538": ("#303139", "#252525", "#f0f6fc"),
    "#10283c": ("#303139", "#252525", "#edf4fc"),
    "#102b40": ("#303c46", "#30271f", "#e7f0fd"),
    "#122c42": ("#34353d", "#282828", "#edf4fc"),
    # Quiet matte / charcoal / ice-blue hover layers.
    "#15334b": ("#393a43", "#2b2b2b", "#e8f1fc"),
    "#173950": ("#363d47", "#2c2c2c", "#e2edf9"),
    "#1c405b": ("#3a3d45", "#2c2c2c", "#e2edf9"),
    "#214866": ("#3b3e48", "#332b24", "#dce8f6"),
    "#234761": ("#3a3d45", "#2c2c2c", "#e2edf9"),
    "#234d68": ("#3d4048", "#2e2e2e", "#e2edf9"),
    "#3c3444": ("#45373e", "#382629", "#fff0f1"),
    "#493140": ("#4a343b", "#3b2627", "#ffe9ec"),
    # Borders, tracks and scroll handles.
    "#1b3b54": ("#484951", "#2b2b2b", "#becddc"),
    "#28516e": ("#535460", "#3b3b3b", "#b8cada"),
    "#286994": ("#43899f", "#a14d17", "#5682b3"),
    "#2a4155": ("#42434b", "#303030", "#bdc9d6"),
    "#2a4b64": ("#4d4e59", "#383838", "#bccddd"),
    "#31506a": ("#6d6e7a", "#666666", "#849cb5"),
    "#33485b": ("#575863", "#494949", "#b9cadb"),
    "#33536e": ("#5c5d69", "#414141", "#aebfd1"),
    "#3689b7": ("#439cb7", "#b6652c", "#759ed7"),
    "#607d98": ("#9695a5", "#858585", "#6e839b"),
    "#71d5ff": ("#71d9ed", "#ffab70", "#477bbd"),
    "#b6eaff": ("#a1e7f3", "#ffc69d", "#2863ad"),
    "#5dcaff": ("#65c9dd", "#df874b", "#467bb6"),
    "#a3e5ff": ("#9de2ec", "#ffc89d", "#255c9c"),
    # Text and monochrome icons.
    "#edf5ff": ("#f4f4f5", "#f5f5f5", "#172b43"),
    "#9db0c7": ("#b7b5c8", "#b3b3b3", "#354e68"),
    "#b9d3ee": ("#d4d3df", "#d7d7d7", "#3f5874"),
    "#b6d4f3": ("#d7d6e1", "#dadada", "#48617d"),
    "#adc9e8": ("#c7c5d6", "#cdcdcd", "#4e6580"),
    "#b9d4ef": ("#d1cfdf", "#d6d6d6", "#48617d"),
    "#b8d3ef": ("#d2d0e0", "#d8d8d8", "#48617d"),
    "#d7e8fa": ("#e5e3ed", "#e7e7e7", "#314b69"),
    "#587088": ("#8f8c9f", "#929292", "#6c8097"),
    "#567087": ("#8f8c9f", "#898989", "#708298"),
    "#718aa1": ("#9b98aa", "#999999", "#708298"),
    # Shared accent also appears as text, so every variant keeps it legible.
    "#20a9ff": ("#00b9ef", "#ff6508", "#17499b"),
    "#55bfff": ("#4ccff2", "#ff9a50", "#205fc5"),
    "#8dd6ff": ("#8ae2f7", "#ffb77f", "#205fc5"),
    "#8edbff": ("#91e3f8", "#ffc394", "#205fc5"),
    "#a1e4ff": ("#acebf9", "#ffd4b2", "#174eab"),
    "#58c1ff": ("#40cdf2", "#ff8733", "#1952ad"),
    "#041522": ("#171b24", "#111111", "#ffffff"),
    # Success, pending and destructive states retain distinct hues.
    "#3de38a": ("#6cdea5", "#6ade91", "#0c5935"),
    "#ffb743": ("#f1c16e", "#efc171", "#784000"),
    "#ffaaa4": ("#ffb6b1", "#ffaaa4", "#b32a31"),
}
_THEME_COLUMNS = {"dark_matte": 0, "dark": 1, "blue_light": 2}
_COLOR_TOKEN = re.compile(r"#[0-9a-fA-F]{6}\b")


def theme_color(color: str, theme_name: str = "blue") -> str:
    if theme_name not in THEME_LABELS:
        raise ValueError(f"Unknown theme: {theme_name}.")
    if theme_name == "blue":
        return color
    variants = _COLOR_VARIANTS.get(color.lower())
    return variants[_THEME_COLUMNS[theme_name]] if variants else color


def theme_stylesheet(source: str, theme_name: str) -> str:
    if theme_name not in THEME_LABELS:
        raise ValueError(f"Unknown theme: {theme_name}.")
    if theme_name == "blue":
        return source
    result = _COLOR_TOKEN.sub(lambda match: theme_color(match.group(), theme_name), source)
    if theme_name == "blue_light":
        for filename in ("arrow-down-s-line.svg", "arrow-up-s-line.svg", "checkbox-circle-fill.svg"):
            result = result.replace(filename, filename.replace(".svg", "-light.svg"))
    return result
