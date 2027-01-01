import logging as log
import math

import yaml

from lutris.util.ubisoft.consts import UBISOFT_CONFIGURATIONS_BLACKLISTED_NAMES
from lutris.util.ubisoft.vdat import iter_protobuf_fields


class UbisoftParser(object):
    def __init__(self):
        self.configuration_raw = None
        self.ownership_raw = None
        self.settings_raw = None
        self.parsed_games = None

    def _convert_data(self, data):
        # calculate object size (konrad's formula)
        if data > 256 * 256:
            data = data - (128 * 256 * math.ceil(data / (256 * 256)))
            data = data - (128 * math.ceil(data / 256))
        else:
            if data > 256:
                data = data - (128 * math.ceil(data / 256))
        return data

    def _parse_ownership_header(self, header):
        offset = 1
        multiplier = 1
        record_size = 0
        tmp_size = 0
        if header[offset - 1] == 0x0A:
            while header[offset] != 0x08 or record_size == 0:
                record_size += header[offset] * multiplier
                multiplier *= 256
                offset += 1
                tmp_size += 1

            record_size = self._convert_data(record_size)

            offset += 1  # skip 0x08

            # look for launch_id
            multiplier = 1
            launch_id = 0

            while header[offset] != 0x10 or header[offset + 1] == 0x10:
                launch_id += header[offset] * multiplier
                multiplier *= 256
                offset += 1

            launch_id = self._convert_data(launch_id)

            offset += 1  # skip 0x10

            multiplier = 1
            launch_id_2 = 0
            while header[offset] != 0x22:
                launch_id_2 += header[offset] * multiplier
                multiplier *= 256
                offset += 1

            launch_id_2 = self._convert_data(launch_id_2)
            return launch_id, launch_id_2, record_size + tmp_size + 1
        else:
            return None, None, None

    def _parse_configuration(self):
        """Yield the records of games in the configuration file. The file is a protobuf message
        whose field 1 is repeated for every record, with these fields:
        1: install ID, 2: launch ID (0 if it's the same), 3: description of the game as YAML"""
        try:
            for number, record in iter_protobuf_fields(self.configuration_raw or b""):
                if number != 1 or not isinstance(record, bytes):
                    continue
                try:
                    fields = dict(iter_protobuf_fields(record))
                    install_id = fields[1]
                    launch_id = fields.get(2, 0)
                    content = fields.get(3, b"")
                    if not (isinstance(install_id, int) and isinstance(launch_id, int) and isinstance(content, bytes)):
                        raise ValueError("Unexpected type of field")
                    # Most records are for DLCs and the like, which can't be started
                    if b"start_game" in content:
                        yield {"install_id": install_id, "launch_id": launch_id or install_id, "content": content}
                except (KeyError, ValueError, IndexError):
                    # The size of the record is known, so the next ones can still be read
                    log.exception("Skipping a damaged record of the Ubisoft configuration")
        except (ValueError, IndexError):
            log.exception("The Ubisoft configuration is damaged, some games may be missing")

    def _parse_ownership(self):
        ownership_content = self.ownership_raw
        global_offset = 0x108
        records = []
        try:
            while global_offset < len(ownership_content):
                data = ownership_content[global_offset:]
                launch_id, launch_id2, record_size = self._parse_ownership_header(data)
                if launch_id:
                    records.append(launch_id)
                    if launch_id2 != launch_id:
                        records.append(launch_id2)
                    global_offset += record_size
                else:
                    break
        except Exception:
            log.exception("parse_ownership failed with exception. Possibly 'ownership' file corrupted")
            return []
        return records

    def _parse_user_settings(self):
        def get_game_id(data, rec_size):
            i = 0
            multiplier = 1
            game_id = 0
            while i < rec_size:
                game_id += data[i] * multiplier
                multiplier *= 256
                i += 1

            if game_id > 256 * 256:
                game_id -= 128 * 256 * math.ceil(game_id / (256 * 256))
                game_id -= 128 * math.ceil(game_id / 256)
            else:
                if game_id > 256:
                    game_id -= 128 * math.ceil(game_id / 256)

            return str(game_id)

        """
            0Ah - file start
            0Ah - hidden games records
                00h -> no hidden games
                !00h -> hidden games (hidden games total entry size)
                    0Ah - SEPARATOR
                    03h - RECORD SIZE
                    08h - SEPARATOR
                    [RECORD_SIZE-1] -> game_ID in konrad's format
                    [..]
            12h -> fav games records
                00h -> no fav games
                !00h -> fav games (fav games total entry size)
                    0Ah - SEPARATOR
                    03h - RECORD SIZE
                    08h - SEPARATOR
                    [RECORD_SIZE-1] -> game_ID in konrad's format
                    [..]
        """
        global_offset = 1
        fav = set()
        hidden = set()
        data = self.settings_raw
        if data[global_offset] != 0:
            buffer = int(data[global_offset])
            fav_records = data[global_offset + 1 : global_offset + buffer + 1]
        else:
            fav_records = []

        global_offset = len(fav_records) + 3
        if data[global_offset] != 0:
            buffer = int(data[global_offset])
            hidden_records = data[global_offset + 1 : global_offset + buffer + 1]
        else:
            hidden_records = []

        pos = 0
        while pos < len(fav_records):
            rec_size = fav_records[pos + 1] - 1
            rec_data = fav_records[pos + 3 : pos + 3 + rec_size]
            fav.add(get_game_id(rec_data, rec_size))
            pos += rec_size + 3

        pos = 0
        while pos < len(hidden_records):
            rec_size = hidden_records[pos + 1] - 1
            rec_data = hidden_records[pos + 3 : pos + 3 + rec_size]
            hidden.add(get_game_id(rec_data, rec_size))
            pos += rec_size + 3

        return fav, hidden

    def _get_field_from_yaml(self, game_yaml, field="name"):
        def to_text(value):
            # YAML reads a name like "1404" as a number. Other types, like booleans, are not a name.
            return str(value) if type(value) in (str, int, float) else ""

        def get_section(parent, key):
            # A section can be present but empty, or not be a section at all
            section = parent.get(key)
            return section if isinstance(section, dict) else {}

        field_value = ""

        if field in game_yaml["root"]:
            field_value = to_text(game_yaml["root"][field])
        # Fallback 1
        if field == "name" and field_value.lower() in UBISOFT_CONFIGURATIONS_BLACKLISTED_NAMES:
            installer = get_section(game_yaml["root"], "installer")
            field_value = to_text(installer.get("game_identifier")) or field_value
        # Fallback 2
        if field_value.lower() in UBISOFT_CONFIGURATIONS_BLACKLISTED_NAMES:
            localizations = get_section(get_section(game_yaml, "localizations"), "default")
            if field_value in localizations:
                field_value = to_text(localizations[field_value])
        return field_value

    def _get_steam_game_properties_from_yaml(self, game_yaml):
        path = ""
        third_party_id = ""
        if "third_party_steam" in game_yaml["root"]["start_game"]:
            path = game_yaml["root"]["start_game"]["third_party_steam"]["game_installation_status_register"]
            third_party_id = game_yaml["root"]["start_game"]["third_party_steam"]["steam_app_id"]
        elif "steam" in game_yaml["root"]["start_game"]:
            path = game_yaml["root"]["start_game"]["steam"]["game_installation_status_register"]
            third_party_id = game_yaml["root"]["start_game"]["steam"]["steam_app_id"]
        return path, third_party_id

    def _get_registry_properties_from_yaml(self, game_yaml):
        try:
            registry_path = game_yaml["root"]["start_game"]["online"]["executables"][0]["working_directory"]["register"]
            try:
                exe = game_yaml["root"]["start_game"]["online"]["executables"][0]["path"]["relative"]
            except KeyError:
                exe = game_yaml["root"]["start_game"]["online"]["executables"][0]["path"]["register"]
        except (KeyError, IndexError, TypeError):
            return None, None
        if isinstance(registry_path, str) and isinstance(exe, str):
            return registry_path, exe
        # YAML can also read a path as a date, which can't be saved as JSON later
        return None, None

    def _parse_game(self, game_yaml, install_id, launch_id):
        space_id = ""
        launch_id = str(launch_id)
        install_id = str(install_id)
        if isinstance(game_yaml["root"].get("space_id"), str):
            space_id = game_yaml["root"]["space_id"]
        game_name = self._get_field_from_yaml(game_yaml, "name")
        thumb_image = self._get_field_from_yaml(game_yaml, "thumb_image")
        registry_path, exe = self._get_registry_properties_from_yaml(game_yaml)
        return {
            "spaceId": space_id,
            "launchId": launch_id,
            "installId": install_id,
            "name": game_name,
            "thumbImage": thumb_image,
            "registryPath": registry_path,
            "exe": exe,
        }

    def _parse_configuration_item(self, conf_item):
        stream = conf_item["content"].decode("utf8", errors="ignore")
        return yaml.load(stream.replace("\t", " "), Loader=yaml.FullLoader)

    def parse_games(self, configuration_data):
        self.configuration_raw = configuration_data
        games = {}  # by install ID, so a damaged record can't replace a good one with the same ID
        for game in self._parse_configuration():
            try:
                yaml_object = self._parse_configuration_item(game)
                # "start_game" can also be just a part of some text
                if not yaml_object or "start_game" not in yaml_object["root"]:
                    continue
                parsed_game = self._parse_game(yaml_object, game["install_id"], game["launch_id"])
            except Exception as ex:
                # One game we can't read should not hide all the others
                log.exception("Skipping unreadable Ubisoft game %s: %s", game["install_id"], ex)
                continue
            # A record without a name is still useful, but not if there's a better one
            if parsed_game["name"] or game["install_id"] not in games:
                games[game["install_id"]] = parsed_game
        yield from games.values()

    def get_owned_local_games(self, ownership_data):
        self.ownership_raw = ownership_data
        return self._parse_ownership()

    def get_game_tags(self, settings_data):
        self.settings_raw = settings_data
        return self._parse_user_settings()
