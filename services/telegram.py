import os
import re
import time
import telebot
import logging
from typing import Dict, List
from core.models import MusicMetadata
from default.default import get_Credentials
from services.audio_compressor import compress_files_to_fit

# 48 MB — limite preventivo antes de enviar ao Telegram (limite real é 50 MB por arquivo)
TELEGRAM_MAX_TOTAL_BYTES = 48 * 1024 * 1024

logger = logging.getLogger(__name__)

class TelegramBot:
    def __init__(self, token=None):
        self.getDefaultsValues = get_Credentials("telegram")["telegram"]
        self.token = token if token is not None else self.getDefaultsValues["token"]["praiseMinistryBot"]
        self.bot = telebot.TeleBot(self.token, parse_mode="MarkdownV2", num_threads=1)
        self.chat_id = self.getDefaultsValues["chat_id"]
        self.topic_id = self.getDefaultsValues["message_thread_id"]
        self.arrangement_topic_id = self.getDefaultsValues.get("arrangement_topic_id", self.topic_id)
        self.transposed_topic_id = self.getDefaultsValues.get("transposed_topic_id", self.topic_id)

    def build_message_link(self, message_id: int) -> str:
        """Gera o link direto do Telegram para uma mensagem específica do grupo."""
        chat_clean = str(self.chat_id).replace("-100", "")
        return f"https://t.me/c/{chat_clean}/{message_id}"

    def _call_with_retry(self, func, *args, max_retries: int = 5, **kwargs):
        """Executa chamada à API do Telegram tratando rate limit (429 Too Many Requests)."""
        for attempt in range(max_retries + 1):
            try:
                return func(*args, **kwargs)
            except telebot.apihelper.ApiTelegramException as e:
                is_rate_limit = getattr(e, "error_code", None) == 429 or "429" in str(e)
                if not is_rate_limit or attempt >= max_retries:
                    raise

                retry_after = None
                result_json = getattr(e, "result_json", None)
                if isinstance(result_json, dict):
                    retry_after = result_json.get("parameters", {}).get("retry_after")
                if retry_after is None:
                    match = re.search(r"retry after (\d+)", str(e), re.IGNORECASE)
                    retry_after = int(match.group(1)) if match else 10

                wait_seconds = int(retry_after) + 1
                logger.warning(
                    f"⏳ Telegram rate limit (429). Aguardando {wait_seconds}s antes de tentar novamente "
                    f"(tentativa {attempt + 1}/{max_retries})..."
                )
                time.sleep(wait_seconds)

    def escape_markdown(self, text: str) -> str:
        """Escapes markdown v2 reserved characters."""
        if not text:
            return ""
        # Characters to escape: _ * [ ] ( ) ~ ` > # + - = | { } . !
        for char in ['_', '*', '[', ']', '(', ')', '~', '`', '>', '#', '+', '-', '=', '|', '{', '}', '.', '!']:
            text = text.replace(char, f'\\{char}')
        return text

    def make_caption(
        self,
        metadata: MusicMetadata,
        map_url: str = None,
        regions: list = None,
        transposed_links: Dict[str, str] = None,
    ) -> str:
        caption = f"🎶 Música: *{self.escape_markdown(metadata.name)}*\n"
        caption += f"🎤 Intérprete: *{self.escape_markdown(metadata.artist)}*\n"
        caption += f"🎼 Tom Original: *{self.escape_markdown(metadata.key)}*\n"
        
        bpm_text = f"{metadata.bpm} BPM" if metadata.bpm > 0 else "0 BPM"
        caption += f"⏳ Andamento: *{self.escape_markdown(bpm_text)} — {self.escape_markdown(metadata.compass)}*\n"
        
        if metadata.elite:
            caption += f"🏆 Elite: ✅\n"
        
        if transposed_links:
            links_str = " · ".join(
                f"[{self.escape_markdown(key_name)}]({url})"
                for key_name, url in transposed_links.items()
            )
            caption += f"\n🎸 *Outros Tons:*\n{links_str}\n"
            
        if metadata.instrument:
            caption += f"🎸 Instrumento: *{self.escape_markdown(metadata.instrument)}*\n"

        if regions:
            caption += f"\n📋 *Estrutura / Arranjo:*\n"
            for region in regions:
                minutos = int(region.start_seconds) // 60
                segundos = int(region.start_seconds) % 60
                time_str = f"{minutos:02d}:{segundos:02d}"
                caption += f"`{time_str}` {self.escape_markdown(region.name)}\n"
            
        if map_url:
            caption += f"\n📋 *[Baixar Mapa Harmônico]({map_url})*\n"

        
            
        return caption

    def make_transposed_caption(
        self,
        metadata: MusicMetadata,
        target_key: str,
        main_audio_link: str = None,
        map_url: str = None,
        regions: list = None,
    ) -> str:
        caption = f"🎶 Música: *{self.escape_markdown(metadata.name)}*\n"
        caption += f"🎤 Intérprete: *{self.escape_markdown(metadata.artist)}*\n"
        caption += f"🎹 Tom: *{self.escape_markdown(target_key)}* _\\(Original: {self.escape_markdown(metadata.key)}\\)_\n"

        if regions:
            caption += f"\n📋 *Estrutura / Arranjo:*\n"
            for region in regions:
                minutos = int(region.start_seconds) // 60
                segundos = int(region.start_seconds) % 60
                time_str = f"{minutos:02d}:{segundos:02d}"
                caption += f"`{time_str}` {self.escape_markdown(region.name)}\n"

        if map_url:
            caption += f"\n📋 *[Baixar Mapa Harmônico]({map_url})*\n"

        if main_audio_link:
            caption += f"\n🔙 *[Voltar ao Post Original]({main_audio_link})*\n"
        return caption

    def make_input_media_audio(
        self,
        filename: str,
        content: bytes,
        caption: str = None,
        metadata: MusicMetadata = None,
        key_label: str = None,
    ):
        from core.name_parser import parse_music_metadata
        clean_filename, _ = os.path.splitext(filename)
        file_meta = parse_music_metadata(clean_filename)
        base_name = metadata.name if metadata else file_meta.name

        if file_meta.instrument:
            inst = file_meta.instrument.strip()
            inst_formatted = inst[0].upper() + inst[1:] if inst else inst
            title = f"{base_name} ({key_label}) - {inst_formatted}" if key_label else f"{base_name} - {inst_formatted}"
        elif " _ " not in clean_filename:
            track_label = clean_filename.strip()
            if metadata and track_label.lower().startswith(metadata.name.lower()):
                track_label = track_label[len(metadata.name):].lstrip(" -_")
            if track_label and track_label.lower() != base_name.lower():
                title = f"{base_name} ({key_label}) - {track_label}" if key_label else f"{base_name} - {track_label}"
            else:
                title = f"{base_name} ({key_label})" if key_label else base_name
        else:
            title = f"{base_name} ({key_label})" if key_label else base_name
        
        return telebot.types.InputMediaAudio(
            media=content,
            title=title,
            caption=caption,
            parse_mode="MarkdownV2"
        )

    def send_audio_group(self, metadata: MusicMetadata, files: Dict[str, bytes], map_url: str = None, regions: list = None) -> int:
        """Envia um grupo de áudios e retorna o message_id da primeira mensagem.
        
        Aplica compressão preventiva se o total de bytes exceder TELEGRAM_MAX_TOTAL_BYTES.
        O envio é sempre feito como media group (nunca individualmente).
        """
        if not files:
            raise ValueError("Nenhum arquivo para enviar")

        # --- Compressão preventiva ---
        total_bytes = sum(len(v) for v in files.values())
        total_mb = total_bytes / 1024 / 1024
        if total_bytes > TELEGRAM_MAX_TOTAL_BYTES:
            logger.warning(
                f"⚠️ Total de áudios de '{metadata.name}' ({total_mb:.1f} MB) "
                f"excede o limite de {TELEGRAM_MAX_TOTAL_BYTES / 1024 / 1024:.0f} MB. "
                f"Aplicando compressão..."
            )
            files = compress_files_to_fit(files, max_total_bytes=TELEGRAM_MAX_TOTAL_BYTES)
        else:
            logger.debug(f"Total de áudios de '{metadata.name}': {total_mb:.1f} MB — dentro do limite.")

        # --- Monta as mídias ---
        audio_medias = []
        is_first = True
        
        for filename, content in files.items():
            caption = self.make_caption(metadata, map_url, regions=regions) if is_first else None
            complete_filename = f"{metadata.name} - {filename}"
            media_content = (complete_filename, content)
            media = self.make_input_media_audio(filename, media_content, caption=caption, metadata=metadata)
            audio_medias.append(media)
            is_first = False
            
        # O Telegram tem limite de 10 mídias por grupo
        if len(audio_medias) > 10:
            logger.warning("Mais de 10 arquivos. Enviando apenas os 10 primeiros no mesmo grupo.")
            audio_medias = audio_medias[:10]

        # --- Envia como grupo ---
        result = self._call_with_retry(
            self.bot.send_media_group,
            self.chat_id,
            media=audio_medias,
            timeout=900,
            message_thread_id=self.topic_id
        )
        return result[0].message_id

    def send_transposed_group(
        self,
        metadata: MusicMetadata,
        target_key: str,
        files: Dict[str, bytes],
        main_audio_link: str = None,
        map_url: str = None,
        regions: list = None,
    ) -> int:
        """Envia um grupo de áudios transpostos para uma tonalidade no tópico auxiliar."""
        if not files:
            raise ValueError("Nenhum arquivo para enviar")

        total_bytes = sum(len(v) for v in files.values())
        if total_bytes > TELEGRAM_MAX_TOTAL_BYTES:
            files = compress_files_to_fit(files, max_total_bytes=TELEGRAM_MAX_TOTAL_BYTES)

        audio_medias = []
        is_first = True
        for filename, content in files.items():
            caption = (
                self.make_transposed_caption(
                    metadata,
                    target_key,
                    main_audio_link=main_audio_link,
                    map_url=map_url,
                    regions=regions,
                )
                if is_first
                else None
            )
            complete_filename = f"{metadata.name} ({target_key}) - {filename}"
            media_content = (complete_filename, content)
            media = self.make_input_media_audio(
                filename,
                media_content,
                caption=caption,
                metadata=metadata,
                key_label=target_key,
            )
            audio_medias.append(media)
            is_first = False

        if len(audio_medias) > 10:
            logger.warning("Mais de 10 arquivos. Enviando apenas os 10 primeiros no mesmo grupo.")
            audio_medias = audio_medias[:10]

        result = self._call_with_retry(
            self.bot.send_media_group,
            self.chat_id,
            media=audio_medias,
            timeout=900,
            message_thread_id=self.transposed_topic_id,
        )
        return result[0].message_id

    def send_document(self, filename: str, content: str, message_thread_id: int) -> int:
        """Sends a document and returns the message_id."""
        with open(filename, "w", encoding="utf-8") as f:
            f.write(content)
            
        with open(filename, "rb") as f:
            msg = self.bot.send_document(
                self.chat_id,
                document=f,
                message_thread_id=message_thread_id
            )
        import os
        os.remove(filename)
        return msg.message_id

    def edit_document(self, message_id: int, filename: str, content: str) -> None:
        """Edits an existing document message."""
        with open(filename, "w", encoding="utf-8") as f:
            f.write(content)
            
        with open(filename, "rb") as f:
            media = telebot.types.InputMediaDocument(f)
            self.bot.edit_message_media(
                chat_id=self.chat_id,
                message_id=message_id,
                media=media
            )
        import os
        os.remove(filename)

    def send_text_message(self, text: str, message_thread_id: int) -> int:
        """Sends a text message and returns the message_id."""
        msg = self._call_with_retry(
            self.bot.send_message,
            self.chat_id,
            text,
            parse_mode="MarkdownV2",
            message_thread_id=message_thread_id
        )
        return msg.message_id

    def edit_text_message(self, message_id: int, text: str) -> None:
        """Edits an existing text message."""
        self._call_with_retry(
            self.bot.edit_message_text,
            text,
            chat_id=self.chat_id,
            message_id=message_id,
            parse_mode="MarkdownV2"
        )

    def edit_message_caption(self, message_id: int, caption: str) -> None:
        """Edits the caption of an existing message (like the first audio in a media group)."""
        self._call_with_retry(
            self.bot.edit_message_caption,
            chat_id=self.chat_id,
            message_id=message_id,
            caption=caption,
            parse_mode="MarkdownV2"
        )

    def get_document_content(self, file_id: str) -> bytes:
        """Downloads a document from Telegram."""
        file_info = self.bot.get_file(file_id)
        downloaded_file = self.bot.download_file(file_info.file_path)
        return downloaded_file

    def get_message(self, message_id: int):
        # We can't directly get a message content by ID via standard API easily without storing it or forwarding
        pass

    def delete_message(self, message_id: int) -> bool:
        try:
            return self.bot.delete_message(chat_id=self.chat_id, message_id=message_id)
        except telebot.apihelper.ApiTelegramException as e:
            if "message to delete not found" in str(e) or "message can't be deleted" in str(e):
                return False
            logger.error(f"Erro ao deletar msg {message_id}: {e}")
            raise
