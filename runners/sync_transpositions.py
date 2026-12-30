import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
from tqdm import tqdm
from core.chord_theory import get_transposition_targets
from core.name_parser import parse_music_metadata
from core.reaper_parser import parse_rpp_regions
from services.audio_transposer import transpose_renders_for_semitones
from services.onedrive import OneDriveClient
from services.storage import OneDriveStorage
from services.telegram import TelegramBot

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def _load_regions_if_available(onedrive: OneDriveClient, folder_id: str) -> list:
    """Tenta carregar regiões do .rpp para preservar a estrutura na legenda principal."""
    try:
        _, rpp_content = onedrive.get_rpp_file(folder_id)
        if not rpp_content:
            return []
        rpp_text = rpp_content.decode("utf-8", errors="ignore")
        return parse_rpp_regions(rpp_text)
    except Exception as e:
        logger.warning(f"Não foi possível carregar regiões do .rpp para {folder_id}: {e}")
        return []


def sync_transpositions_for_folder(
    folder_id: str,
    folder_name: str,
    onedrive: OneDriveClient,
    bot: TelegramBot,
    storage: OneDriveStorage,
    max_semitones: int = 6,
    force_update: bool = False,
    bitrate_kbps: int = 96,
    fine: bool = False,
) -> dict[str, int]:
    """Gera e envia versões transpostas de todos os renders para o tópico auxiliar."""
    metadata = parse_music_metadata(folder_name)
    targets = get_transposition_targets(metadata.key, max_semitones=max_semitones)

    if not targets or any(not k for _, k in targets):
        logger.warning(f"⚠️ Tom inválido ou ausente para '{metadata.name}' (key='{metadata.key}'). Pulando.")
        return {}

    existing_entry = storage.get_synced_info(folder_id, metadata.name)
    existing_transposed = existing_entry.get("transposed_message_ids", {})
    if existing_transposed and not force_update:
        logger.debug(f"Pula {metadata.name} - transposições já sincronizadas")
        return existing_transposed

    logger.info(
        f"🎹 Processando transposições ({targets[0][0]:+d} a {targets[-1][0]:+d} st, {len(targets)} tons) "
        f"para '{metadata.name}' (Tom original: {metadata.key})..."
    )
    render_files = onedrive.get_renders(folder_id)
    if not render_files:
        logger.warning(f"⚠️ Nenhum áudio encontrado em '1 _ Renders' para '{metadata.name}'.")
        return {}

    semitones_list = [st for st, _ in targets]
    transposed_by_st = transpose_renders_for_semitones(
        render_files,
        semitones_list,
        bitrate_kbps=bitrate_kbps,
        fine=fine,
    )

    main_msg_id = existing_entry.get("message_id")
    main_audio_link = bot.build_message_link(main_msg_id) if main_msg_id else None
    map_url = existing_entry.get("arrangement_txt_link") or existing_entry.get("arrangement_message_id")
    regions = _load_regions_if_available(onedrive, folder_id)

    transposed_msg_ids: dict[str, int] = {}
    transposed_links: dict[str, str] = {}

    for semitones, target_key in targets:
        files_for_key = transposed_by_st.get(semitones, {})
        if not files_for_key:
            continue

        logger.info(f"📤 Enviando '{metadata.name}' no tom {target_key} ({len(files_for_key)} faixas)...")
        msg_id = bot.send_transposed_group(
            metadata=metadata,
            target_key=target_key,
            files=files_for_key,
            main_audio_link=main_audio_link,
            map_url=map_url,
            regions=regions,
        )
        transposed_msg_ids[target_key] = msg_id
        transposed_links[target_key] = bot.build_message_link(msg_id)

    if not transposed_msg_ids:
        return {}

    storage.mark_transpositions_synced(folder_id, transposed_msg_ids, metadata=metadata)
    logger.info(f"✅ Transposições de '{metadata.name}' salvas ({len(transposed_msg_ids)} tons).")

    if main_msg_id:
        try:
            new_caption = bot.make_caption(
                metadata,
                map_url=map_url,
                regions=regions,
                transposed_links=transposed_links,
            )
            bot.edit_message_caption(main_msg_id, new_caption)
            logger.info(f"✅ Legenda principal atualizada com links de outros tons (msg_id={main_msg_id}).")
        except Exception as e:
            logger.warning(f"Não foi possível atualizar a legenda principal de '{metadata.name}': {e}")

    return transposed_msg_ids


def main(
    test_mode: bool = False,
    limit: int = None,
    max_semitones: int = 6,
    folder: str = None,
    folder_id: str = None,
    force_update: bool = False,
    bitrate_kbps: int = 96,
    fine: bool = False,
    music_workers: int = 2,
):
    onedrive = OneDriveClient()
    onedrive.authenticate()

    bot = TelegramBot()
    storage = OneDriveStorage(onedrive)
    storage.load()  # pré-carrega o cache antes de iniciar threads

    logger.info("Recuperando lista de pastas do OneDrive...")
    music_list = onedrive.get_file_list()

    candidates = []
    for item in music_list:
        if "file" in item:
            continue

        item_id = item["id"]
        item_name = item["name"]

        if folder_id and item_id != folder_id:
            continue
        if folder and folder.lower() not in item_name.lower():
            continue

        candidates.append((item_id, item_name))
        if folder_id:
            break

    if test_mode:
        candidates = candidates[:1]
    elif limit:
        candidates = candidates[:limit]

    processed = 0
    workers = 1 if len(candidates) <= 1 else max(1, music_workers)

    def _run_folder(item_tuple: tuple[str, str]) -> dict[str, int]:
        fid, fname = item_tuple
        return sync_transpositions_for_folder(
            folder_id=fid,
            folder_name=fname,
            onedrive=onedrive,
            bot=bot,
            storage=storage,
            max_semitones=max_semitones,
            force_update=force_update,
            bitrate_kbps=bitrate_kbps,
            fine=fine,
        )

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_run_folder, c) for c in candidates]
        for future in tqdm(as_completed(futures), total=len(futures), desc="Sincronizando transposições"):
            try:
                if future.result():
                    processed += 1
            except Exception as e:
                logger.error(f"Erro ao processar transposição em thread: {e}")

    logger.info(f"Concluído! {processed} música(s) transposta(s).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Gera e envia áudios em tonalidades alteradas para o Telegram.")
    parser.add_argument("--test", action="store_true", help="Processa apenas 1 música (modo teste)")
    parser.add_argument("--limit", type=int, default=None, help="Processa no máximo N músicas")
    parser.add_argument("--range", type=int, default=6, help="Quantidade de semitons acima e abaixo (padrão: 6, cobre todos os 12 tons)")
    parser.add_argument("--bitrate", type=int, default=96, help="Bitrate MP3 em kbps (padrão: 96)")
    parser.add_argument("--fine", action="store_true", help="Usa motor R3 de alta qualidade (mais lento)")
    parser.add_argument("--workers", type=int, default=2, help="Quantidade de músicas processadas em paralelo (padrão: 2)")
    parser.add_argument("--folder", type=str, default=None, help="Filtra e processa apenas uma pasta pelo nome")
    parser.add_argument("--folder-id", type=str, default=None, help="Processa uma pasta específica pelo ID exato")
    parser.add_argument("--force", action="store_true", help="Força o reenvio mesmo se já sincronizado")
    args = parser.parse_args()

    main(
        test_mode=args.test,
        limit=args.limit,
        max_semitones=args.range,
        folder=args.folder,
        folder_id=args.folder_id,
        force_update=args.force,
        bitrate_kbps=args.bitrate,
        fine=args.fine,
        music_workers=args.workers,
    )
