import unittest
from unittest.mock import MagicMock, patch

from core.chord_theory import get_transposition_targets, transpose_key
from core.models import MusicMetadata
from core.name_parser import parse_music_metadata
from runners.sync_transpositions import sync_transpositions_for_folder
from services.audio_transposer import transpose_audio, transpose_renders_for_semitones
from services.storage import OneDriveStorage
from services.telegram import TelegramBot


class TestTrackNamingFix(unittest.TestCase):
    def test_pattern_b_with_unlisted_instruments_and_voices(self):
        cases = [
            ("Vozes _ Efesios 1 _ C _ Projeto Sola _ 82BPM _ 6.8", "Vozes"),
            ("Soprano _ Efesios 1 _ C _ Projeto Sola _ 82BPM _ 6.8", "Soprano"),
            ("Violao _ Efesios 1 _ C _ Projeto Sola _ 82BPM _ 6.8", "Violao"),
            ("Back Vocal _ Efesios 1 _ C _ Projeto Sola _ 82BPM _ 6.8", "Back Vocal"),
            ("InstrumentoCustom _ Efesios 1 _ C _ Projeto Sola _ 82BPM _ 6.8", "InstrumentoCustom"),
        ]
        for folder_name, expected_instrument in cases:
            meta = parse_music_metadata(folder_name)
            self.assertEqual(meta.instrument, expected_instrument)
            self.assertEqual(meta.name, "Efesios 1")
            self.assertEqual(meta.key, "C")

    @patch("services.telegram.get_Credentials")
    def test_make_input_media_audio_titles(self, mock_creds):
        mock_creds.return_value = {
            "telegram": {
                "token": {"praiseMinistryBot": "123:ABC"},
                "chat_id": -100123456,
                "message_thread_id": 10,
                "transposed_topic_id": 20,
            }
        }
        bot = TelegramBot()
        meta = MusicMetadata(name="Efesios 1", artist="Projeto Sola", key="C", bpm=82.0, compass="6/8", elite=False)

        m1 = bot.make_input_media_audio("Vozes _ Efesios 1 _ C _ Projeto Sola _ 82BPM _ 6.8.mp3", b"x", metadata=meta)
        self.assertEqual(m1.title, "Efesios 1 - Vozes")

        m2 = bot.make_input_media_audio("Guitarra.wav", b"x", metadata=meta)
        self.assertEqual(m2.title, "Efesios 1 - Guitarra")

        m3 = bot.make_input_media_audio("Efesios 1 - Teclado.m4a", b"x", metadata=meta)
        self.assertEqual(m3.title, "Efesios 1 - Teclado")

        m4 = bot.make_input_media_audio("Baixo.mp3", b"x", metadata=meta, key_label="D")
        self.assertEqual(m4.title, "Efesios 1 (D) - Baixo")


class TestKeyTransposition(unittest.TestCase):
    def test_transpose_key_major_and_minor(self):
        self.assertEqual(transpose_key("C", 2), "D")
        self.assertEqual(transpose_key("C", -1), "B")
        self.assertEqual(transpose_key("G", 1), "Ab")
        self.assertEqual(transpose_key("Em", 2), "F#m")
        self.assertEqual(transpose_key("Bm", 2), "C#m")
        self.assertEqual(transpose_key("Am", 5), "Dm")
        self.assertEqual(transpose_key("", 2), "")
        self.assertEqual(transpose_key("Jesus We Love You", 2), "")
        self.assertEqual(transpose_key("All is for your glory", 2), "")

    def test_get_transposition_targets_range_5(self):
        targets = get_transposition_targets("C", max_semitones=5)
        self.assertEqual(len(targets), 11)
        self.assertEqual(
            targets,
            [
                (-5, "G"),
                (-4, "Ab"),
                (-3, "A"),
                (-2, "Bb"),
                (-1, "B"),
                (0, "C"),
                (1, "Db"),
                (2, "D"),
                (3, "Eb"),
                (4, "E"),
                (5, "F"),
            ],
        )

    def test_get_transposition_targets_default_covers_all_12_keys(self):
        targets_d = get_transposition_targets("D")
        self.assertEqual(len(targets_d), 12)
        self.assertEqual(len({key for _, key in targets_d}), 12)
        self.assertIn((6, "Ab"), targets_d)

        targets_c = get_transposition_targets("C")
        self.assertEqual(len(targets_c), 12)
        self.assertEqual(len({key for _, key in targets_c}), 12)
        self.assertIn((6, "Gb"), targets_c)

        targets_c_7 = get_transposition_targets("C", max_semitones=7)
        self.assertEqual(len(targets_c_7), 12)
        self.assertEqual(len({key for _, key in targets_c_7}), 12)

        targets_no_orig = get_transposition_targets("C", include_original=False)
        self.assertEqual(len(targets_no_orig), 11)
        self.assertNotIn((0, "C"), targets_no_orig)

    def test_parse_non_standard_folder_names(self):
        meta_medley = parse_music_metadata(
            "Silent Night _ Jesus We Love You _ Maverick _ D -88.50BPM _ 4.4"
        )
        self.assertEqual(meta_medley.name, "Silent Night / Jesus We Love You")
        self.assertEqual(meta_medley.artist, "Maverick")
        self.assertEqual(meta_medley.key, "D")
        self.assertEqual(meta_medley.bpm, 88.5)
        self.assertEqual(meta_medley.compass, "4/4")
        self.assertIsNone(meta_medley.instrument)

        meta_medley_inst = parse_music_metadata(
            "Baixo _ Silent Night _ Jesus We Love You _ Maverick _ D -88.50BPM _ 4.4"
        )
        self.assertEqual(meta_medley_inst.instrument, "Baixo")
        self.assertEqual(meta_medley_inst.name, "Silent Night / Jesus We Love You")
        self.assertEqual(meta_medley_inst.artist, "Maverick")
        self.assertEqual(meta_medley_inst.key, "D")
        self.assertEqual(meta_medley_inst.bpm, 88.5)
        self.assertEqual(meta_medley_inst.compass, "4/4")

        meta_medley_sep = parse_music_metadata(
            "Silent Night _ Jesus We Love You _ Maverick _ D _ 88.50BPM _ 4.4"
        )
        self.assertEqual(meta_medley_sep.name, "Silent Night / Jesus We Love You")
        self.assertEqual(meta_medley_sep.artist, "Maverick")
        self.assertEqual(meta_medley_sep.key, "D")
        self.assertEqual(meta_medley_sep.bpm, 88.5)
        self.assertEqual(meta_medley_sep.compass, "4/4")
        self.assertIsNone(meta_medley_sep.instrument)

        meta_key_bpm = parse_music_metadata(
            "Jesus We Love You _ Maverick _ D -88.50BPM _ 4.4"
        )
        self.assertEqual(meta_key_bpm.name, "Jesus We Love You")
        self.assertEqual(meta_key_bpm.artist, "Maverick")
        self.assertEqual(meta_key_bpm.key, "D")
        self.assertEqual(meta_key_bpm.bpm, 88.5)
        self.assertEqual(meta_key_bpm.compass, "4/4")
        self.assertIsNone(meta_key_bpm.instrument)


class TestAudioTransposer(unittest.TestCase):
    def test_transpose_audio_zero_semitones_returns_original(self):
        self.assertEqual(transpose_audio(b"raw-bytes", 0), b"raw-bytes")

    @patch("services.audio_transposer.encode_wav_to_mp3", return_value=b"mp3-bytes")
    @patch("services.audio_transposer.transpose_wav_file")
    @patch("services.audio_transposer.decode_to_wav")
    @patch("services.audio_transposer._rubberband_available", return_value=True)
    @patch("services.audio_transposer._ffmpeg_available", return_value=True)
    def test_transpose_renders_decodes_once_per_track(
        self, mock_ff, mock_rb, mock_decode, mock_transpose, mock_encode
    ):
        renders = {"Baixo.wav": b"wav1", "Bateria.mp3": b"mp3_2"}
        semitones = [-2, -1, 1, 2]

        out = transpose_renders_for_semitones(renders, semitones)

        self.assertEqual(mock_decode.call_count, 2)
        self.assertEqual(mock_transpose.call_count, 8)
        self.assertEqual(mock_encode.call_count, 8)
        self.assertEqual(set(out.keys()), {-2, -1, 1, 2})
        self.assertEqual(set(out[2].keys()), {"Baixo.mp3", "Bateria.mp3"})


class TestTelegramAndStorageTranspositions(unittest.TestCase):
    @patch("services.telegram.get_Credentials")
    def test_make_caption_shows_only_key_names_for_transpositions(self, mock_creds):
        mock_creds.return_value = {
            "telegram": {
                "token": {"praiseMinistryBot": "123:ABC"},
                "chat_id": -100123456,
                "message_thread_id": 10,
                "transposed_topic_id": 20,
            }
        }
        bot = TelegramBot()
        meta = MusicMetadata(name="Efesios 1", artist="Projeto Sola", key="C", bpm=82.0, compass="6/8", elite=False)
        links = {"G": "https://t.me/c/123456/101", "D": "https://t.me/c/123456/102"}

        caption = bot.make_caption(meta, transposed_links=links)
        self.assertIn("Instrumentos:", caption)
        self.assertIn("[G](https://t.me/c/123456/101)", caption)
        self.assertIn("[D](https://t.me/c/123456/102)", caption)
        self.assertNotIn("-5", caption)
        self.assertNotIn("+2", caption)

        region = MagicMock(start_seconds=65.0, name="Refrão")
        transposed_caption = bot.make_transposed_caption(
            meta,
            target_key="D",
            main_audio_link="https://t.me/c/123456/42",
            map_url="https://1drv.ms/map",
            regions=[region],
        )
        self.assertIn("Estrutura / Arranjo:", transposed_caption)
        self.assertIn("01:05", transposed_caption)
        self.assertIn("Baixar Mapa Harmônico", transposed_caption)
        self.assertIn("Voltar ao Post Original", transposed_caption)

    @patch("services.telegram.get_Credentials")
    def test_send_transposed_group_uses_transposed_topic(self, mock_creds):
        mock_creds.return_value = {
            "telegram": {
                "token": {"praiseMinistryBot": "123:ABC"},
                "chat_id": -100123456,
                "message_thread_id": 10,
                "transposed_topic_id": 99,
            }
        }
        bot = TelegramBot()
        bot.bot = MagicMock()
        bot.bot.send_media_group.return_value = [MagicMock(message_id=555)]

        meta = MusicMetadata(name="Efesios 1", artist="Projeto Sola", key="C", bpm=82.0, compass="6/8", elite=False)
        msg_id = bot.send_transposed_group(
            metadata=meta,
            target_key="D",
            files={"Baixo.mp3": b"123", "Bateria.mp3": b"456"},
            main_audio_link="https://t.me/c/123456/42",
        )

        self.assertEqual(msg_id, 555)
        _, kwargs = bot.bot.send_media_group.call_args
        self.assertEqual(kwargs["message_thread_id"], 99)

    def test_storage_mark_transpositions_preserves_existing_fields(self):
        mock_onedrive = MagicMock()
        storage = OneDriveStorage(mock_onedrive)
        storage._cache = {
            "FOLDER_1": {
                "message_id": 42,
                "arrangement_txt_link": "https://1drv.ms/txt",
                "music_name": "Efesios 1",
                "status": "success",
            }
        }
        storage.save = MagicMock()

        storage.mark_transpositions_synced("FOLDER_1", {"D": 555, "E": 556})

        saved = storage.save.call_args[0][0]["FOLDER_1"]
        self.assertEqual(saved["message_id"], 42)
        self.assertEqual(saved["arrangement_txt_link"], "https://1drv.ms/txt")
        self.assertEqual(saved["transposed_message_ids"], {"D": 555, "E": 556})

    @patch("runners.sync_transpositions.transpose_renders_for_semitones")
    def test_sync_transpositions_for_folder_flow(self, mock_transpose):
        mock_onedrive = MagicMock()
        mock_onedrive.get_renders.return_value = {"Baixo.mp3": b"a", "Bateria.mp3": b"b"}
        mock_onedrive.get_rpp_file.return_value = (None, None)

        mock_bot = MagicMock()
        mock_bot.build_message_link.side_effect = lambda mid: f"https://t.me/c/123/{mid}"
        mock_bot.send_transposed_group.side_effect = list(range(200, 211))

        mock_storage = MagicMock()
        mock_storage.get_synced_info.return_value = {
            "message_id": 42,
            "arrangement_txt_link": "https://1drv.ms/map",
        }

        mock_transpose.return_value = {
            st: {"Baixo.mp3": b"x", "Bateria.mp3": b"y"}
            for st in range(-5, 6)
        }

        result = sync_transpositions_for_folder(
            folder_id="FOLDER_1",
            folder_name="Efesios 1 _ C _ Projeto Sola _ 82BPM _ 6.8",
            onedrive=mock_onedrive,
            bot=mock_bot,
            storage=mock_storage,
            max_semitones=5,
        )

        self.assertEqual(len(result), 11)
        self.assertEqual(mock_bot.send_transposed_group.call_count, 11)
        mock_storage.mark_transpositions_synced.assert_called_once()
        mock_bot.edit_message_caption.assert_called_once()
        _, send_kwargs = mock_bot.send_transposed_group.call_args
        self.assertEqual(send_kwargs["map_url"], "https://1drv.ms/map")
        self.assertEqual(send_kwargs["regions"], [])

    @patch("runners.sync_transpositions.transpose_renders_for_semitones")
    def test_sync_transpositions_default_12_keys_and_medley_name(self, mock_transpose):
        mock_onedrive = MagicMock()
        mock_onedrive.get_renders.return_value = {"Baixo.mp3": b"a"}
        mock_onedrive.get_rpp_file.return_value = (None, None)

        mock_bot = MagicMock()
        mock_bot.build_message_link.side_effect = lambda mid: f"https://t.me/c/123/{mid}"
        mock_bot.send_transposed_group.side_effect = list(range(300, 312))

        mock_storage = MagicMock()
        mock_storage.get_synced_info.return_value = {
            "message_id": 99,
            "arrangement_txt_link": "https://1drv.ms/map2",
        }

        mock_transpose.return_value = {
            st: {"Baixo.mp3": b"x"}
            for st in range(-5, 7)
        }

        result = sync_transpositions_for_folder(
            folder_id="FOLDER_MEDLEY",
            folder_name="Silent Night _ Jesus We Love You _ Maverick _ D -88.50BPM _ 4.4",
            onedrive=mock_onedrive,
            bot=mock_bot,
            storage=mock_storage,
        )

        self.assertEqual(len(result), 12)
        self.assertIn("Ab", result)
        self.assertEqual(mock_bot.send_transposed_group.call_count, 12)


if __name__ == "__main__":
    unittest.main()
