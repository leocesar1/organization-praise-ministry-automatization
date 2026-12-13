#!/bin/bash

# Script para baixar uma pasta de música completa do OneDrive para a pasta Downloads do Mac.
# Pode ser acionado diretamente pelo aplicativo Atalhos (Shortcuts), Automator ou terminal.

# Vai para o diretório raiz do projeto
cd "/Users/marques/Documents/Pessoal/organization-praise-ministry-automatization" || exit 1

# Ativa o ambiente virtual
if [ -f "venv/bin/activate" ]; then
    source venv/bin/activate
else
    echo "Ambiente virtual não encontrado em venv/bin/activate" >&2
    exit 1
fi

echo "Buscando músicas no OneDrive..."
TMP_JSON=$(mktemp /tmp/musicas_download.XXXXXX.json)
trap 'rm -f "$TMP_JSON"' EXIT

# 1. Busca a lista de músicas do OneDrive dinamicamente
venv/bin/python -m runners.list_musics > "$TMP_JSON"

if [ ! -s "$TMP_JSON" ]; then
    osascript -e 'display alert "Erro no OneDrive" message "Não foi possível carregar a lista de músicas do OneDrive." as critical'
    exit 1
fi

# 2. Executa o formulário nativo JXA
ESCOLHA=$(osascript -l JavaScript scripts/formulario_download_musica.js "$TMP_JSON")

# 3. Se o usuário cancelou ou fechou, encerra
if [ -z "$ESCOLHA" ]; then
    echo "Operação cancelada pelo usuário."
    exit 0
fi

# 4. Extrai o ID e o nome da música selecionada
FOLDER_ID=$(echo "$ESCOLHA" | venv/bin/python -c "import sys, json; print(json.load(sys.stdin).get('folder_id', ''))")
MUSIC_NAME=$(echo "$ESCOLHA" | venv/bin/python -c "import sys, json; print(json.load(sys.stdin).get('name', ''))")

if [ -z "$FOLDER_ID" ]; then
    echo "ID da música inválido." >&2
    exit 1
fi

# 5. Solicita o diretório de destino via formulário nativo JXA (padrão: ~/Downloads)
DEST_DIR=$(osascript -l JavaScript scripts/seletor_pasta_download.js)

if [ -z "$DEST_DIR" ]; then
    echo "Operação cancelada pelo usuário."
    exit 0
fi

if [ ! -d "$DEST_DIR" ]; then
    echo "Diretório de destino inválido: $DEST_DIR" >&2
    exit 1
fi

echo "Iniciando download de '$MUSIC_NAME' para '$DEST_DIR'..."

# 6. Executa o download da pasta inteira para o diretório escolhido
DEST_PATH=$(venv/bin/python -m runners.download_music --folder-id "$FOLDER_ID" --dest-dir "$DEST_DIR" | tail -n 1)

STATUS=$?
if [ $STATUS -eq 0 ] && [ -n "$DEST_PATH" ] && [ -d "$DEST_PATH" ]; then
    echo "Download concluído em: $DEST_PATH"

    # 7. Extrai possíveis arquivos compactados (.zip nativo e .rar via unar) em múltiplas varreduras
    export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
    echo "Verificando arquivos compactados (.zip / .rar) em: $DEST_PATH"
    PROCESSED_ARCHIVES=$(mktemp /tmp/processed_archives.XXXXXX)
    trap 'rm -f "$TMP_JSON" "$PROCESSED_ARCHIVES"' EXIT

    FOUND_ANY=0
    while true; do
        EXTRACTED_IN_PASS=0
        while IFS= read -r -d '' ARCHIVE; do
            if grep -Fxq "$ARCHIVE" "$PROCESSED_ARCHIVES"; then
                continue
            fi

            echo "$ARCHIVE" >> "$PROCESSED_ARCHIVES"
            FOUND_ANY=1
            ARCHIVE_DIR=$(dirname "$ARCHIVE")
            ARCHIVE_EXT="${ARCHIVE##*.}"
            ARCHIVE_EXT_LOWER=$(echo "$ARCHIVE_EXT" | tr '[:upper:]' '[:lower:]')

            if [ "$ARCHIVE_EXT_LOWER" = "zip" ]; then
                echo "Extraindo ZIP: $ARCHIVE"
                if unzip -oq "$ARCHIVE" -d "$ARCHIVE_DIR"; then
                    EXTRACTED_IN_PASS=1
                else
                    echo "Aviso: falha ao extrair '$ARCHIVE'." >&2
                fi
            elif [ "$ARCHIVE_EXT_LOWER" = "rar" ]; then
                if command -v unar >/dev/null 2>&1; then
                    echo "Extraindo RAR: $ARCHIVE"
                    if unar -f -o "$ARCHIVE_DIR" "$ARCHIVE"; then
                        EXTRACTED_IN_PASS=1
                    else
                        echo "Aviso: falha ao extrair '$ARCHIVE'." >&2
                    fi
                else
                    echo "Aviso: 'unar' não encontrado no PATH. Instale com 'brew install unar' para extrair '$ARCHIVE'." >&2
                fi
            fi
        done < <(find "$DEST_PATH" -type f \( -iname "*.zip" -o -iname "*.rar" \) -print0)

        if [ "$EXTRACTED_IN_PASS" -eq 0 ]; then
            break
        fi
    done

    if [ "$FOUND_ANY" -eq 0 ]; then
        echo "Nenhum arquivo .zip ou .rar encontrado."
    fi

    osascript -e "display notification \"Pasta completa baixada.\" with title \"Download Concluído!\" subtitle \"$MUSIC_NAME\" sound name \"Glass\""
    # Abre a pasta baixada diretamente no Finder
    open "$DEST_PATH"
else
    echo "Erro ao baixar a música." >&2
    osascript -e "display alert \"Erro no Download\" message \"Ocorreu um erro ao baixar a música '$MUSIC_NAME'. Verifique o terminal para detalhes.\" as critical"
    exit $STATUS
fi
