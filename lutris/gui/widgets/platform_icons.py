"""Finds the names of the symbolic icons that represent platforms.

The icons come with the Lutris runtime, and an icon is usually named after its platform:
"Sega Saturn" has 'segasaturn-symbolic'. That does not work for every platform a game can have:

- Some icons have a different name, like 'nintendon64' for "Nintendo 64".
- The Libretro runner uses the core's own name for systems it does not know, like "DOS".
- The Lutris website has its own names too, like "NES". They are shown for the games in its library.
- Runners translate the names of their platforms, but the icon names are always English.

This only affects which icon is shown. The platform of a game must not be changed to match an icon,
because the library sync uses it to tell games apart."""

from gettext import gettext as _

from lutris.util import cache_single

# The platforms each icon stands for. Platforms that already match the name of their icon are
# listed as well if a runner translates them, so the translated name can be recognized.
# Icons of emulators are only used here if they show the platform and not the emulator's own logo.
#
# Icons marked as "proposed" are not in the runtime yet, but in this pull request:
# https://github.com/lutris/lutris-runtime/pull/10
PLATFORMS_BY_ICON = {
    "amiga": [  # All of the runtime's Amiga icons are the same image
        "Amiga",
        "Amiga 500",
        "Amiga 500+",
        "Amiga 600",
        "Amiga 1000",
        "Amiga 1200",
        "Amiga 3000",
        "Amiga 4000",
        "Amiga CD32",
    ],
    "arcade": [
        "Arcade",
        "CP System I",
        "CP System I/II",
        "CP System II",
        "CP System III",
        "Hikaru / Gaelco",
        "Laserdisc Arcade",
        "Laserdisc arcade game",
        "Lindbergh",
        "Model 1",
        "Model 2",
        "Model 3",
    ],
    "atari800": [  # The Atari logo
        "Atari 130XE",
        "Atari 400",
        "Atari 5200",
        "Atari 600XL",
        "Atari 7800",
        "Atari 8-bit",
        "Atari 8-bit Family",
        "Atari 800",
        "Atari 800XL",
        "Atari 8bit computers",
        "Atari Jaguar",
        "Atari Lynx",
        "Atari ST",
        "Atari ST/STE/TT/Falcon",
        "Jaguar",
        "Lynx",
    ],
    "bandaiwonderswan": [  # Proposed
        "Bandai WonderSwan",
        "Bandai WonderSwan Color",
        "WonderSwan",
        "WonderSwan Color",
    ],
    "jzintv": ["Intellivision"],  # The console's controller
    "linux": ["Linux"],
    "microsoftxbox360": ["Microsoft Xbox 360", "Xbox 360"],  # Proposed
    "ms-dos": ["DOS", "MS-DOS"],
    "msx_msx2_msx2+": [
        "Microsoft MSX",
        "MSX",
        "MSX, MSX2, MSX2+, MSX turboR",
        "MSX/MSX2/MSX2+/turbo R",
        "MSX2",
    ],
    "necpc-98": ["PC-98"],
    "necpcengine": [  # Proposed
        "NEC PC Engine TurboGrafx-16",
        "PC Engine SuperGrafx",
        "PC Engine/PCE-CD",
        "PC Engine/SuperGrafx/CD",
        "PC Engine/SuperGrafx/CD/LaserActive",
        "TurboGrafx CD",
        "TurboGrafx-16",
        "TurboGrafx-16/PC Engine",
        "Turbografx-16/PC Engine CD",
    ],
    "nintendo3ds": ["Nintendo 3DS"],
    "nintendods": ["Nintendo DS"],
    "nintendogameboy": ["Game Boy"],
    "nintendogameboy(color)": [
        "Game Boy/Game Boy Color/Super Game Boy",
        "Nintendo Game Boy (Color)",
        "Nintendo Game Boy Color",
    ],
    "nintendogba": ["Game Boy Advance (2-4 linked players)", "Nintendo Game Boy Advance"],  # Proposed
    "nintendogamecube": ["GameCube", "Nintendo GameCube"],
    "nintendon64": ["Nintendo 64"],
    "nintendones": ["NES", "Nintendo NES"],
    "nintendosnes": ["Nintendo SNES", "Super Nintendo"],
    "nintendoswitch": ["Nintendo Switch"],
    "nintendowii": ["Nintendo Wii"],
    "osmose": ["Sega Master System"],  # The console
    "pico8": ["PICO-8"],
    "segadreamcast": ["Dreamcast", "Sega Dreamcast"],
    "segamegadrive": ["Sega Genesis / Mega Drive", "Sega Genesis/Mega Drive"],  # Proposed
    "segasaturn": ["Sega Saturn"],
    "sonyplaystation": ["Sony PlayStation"],
    "sonyplaystation2": ["Sony PlayStation 2"],
    "sonyplaystation3": ["PlayStation 3", "Sony PlayStation 3"],
    "sonyplaystationportable": ["Sony PlayStation Portable", "Sony PSP"],
    "stella": ["Atari 2600"],  # The console's joystick
    "vice": [  # The Commodore logo
        "C128",
        "C64",
        "C64 SuperCPU",
        "C64DTV",
        "CBM-5x0",
        "CBM-II",
        "Commodore 128",
        "Commodore 16",
        "Commodore 16/Plus4",
        "Commodore 64",
        "Commodore C64/128",
        "Commodore CBM II",
        "Commodore CDTV",
        "Commodore PET",
        "Commodore Plus/4",
        "Commodore VIC-20",
        "Commodore VIC20",
        "PET",
        "PLUS/4",
        "VIC-20",
    ],
    "web": ["Browser", "Web"],
    "windows": ["Windows"],
}


@cache_single
def _get_english_names() -> dict[str, str]:
    """Map each platform name in PLATFORMS_BY_ICON to its English name, both from English itself
    and from the user's language."""
    platforms = [platform for platforms in PLATFORMS_BY_ICON.values() for platform in platforms]
    # The names are marked for translation where the runners define them. English names take
    # precedence, in case a translation is the same as the English name of another platform.
    return {**{_(platform): platform for platform in platforms}, **{platform: platform for platform in platforms}}


def split_platforms(platforms: str) -> list[str]:
    """Split the platforms of a game, which are separated by commas if there are several."""
    if platforms in _get_english_names():
        return [platforms]  # a single platform with commas in its name, like MSX
    return [platform.strip() for platform in platforms.split(",")]


def get_platform_icon_candidates(platform: str) -> list[str]:
    """Return the names of the symbolic icons that fit a platform, best first. The runtime may have
    none of them, as it does not have an icon for every platform."""
    platform = _get_english_names().get(platform, platform)
    # An icon named after the platform always comes first, so an icon that is added to the runtime
    # or renamed there is used without having to change the list above.
    icons = [platform.lower().replace(" ", "").replace("/", "_")]
    icons += [icon for icon, platforms in PLATFORMS_BY_ICON.items() if platform in platforms]
    return [icon + "-symbolic" for icon in dict.fromkeys(icons)]
