import os
import threading
import time
import msal
import requests
import logging
from typing import List, Dict, Any
from default.default import get_Credentials

logger = logging.getLogger(__name__)

class OneDriveClient:
    def __init__(self):
        creds = get_Credentials("onedrive")["onedrive"]
        self.client_id = creds["client_id"]
        # tenant id is typically 'common' for personal/multi-tenant accounts
        self.authority = "https://login.microsoftonline.com/common"
        self.scopes = ["Files.ReadWrite"]
        self.token_cache = msal.SerializableTokenCache()
        self.cache_file = "onedrive_token.json"
        
        if os.path.exists(self.cache_file):
            with open(self.cache_file, "r") as f:
                self.token_cache.deserialize(f.read())
                
        self.app = msal.PublicClientApplication(
            self.client_id, authority=self.authority,
            token_cache=self.token_cache
        )
        self.access_token = None
        self._token_expires_at = 0.0
        self._auth_lock = threading.Lock()
        self.base_url = "https://graph.microsoft.com/v1.0"

    def authenticate(self, force_refresh: bool = False) -> None:
        """Authenticate using Device Code Flow or refresh silently if needed."""
        with self._auth_lock:
            if not force_refresh and self.access_token and time.time() < (self._token_expires_at - 300):
                return

            accounts = self.app.get_accounts()
            result = None
            
            if accounts:
                logger.info("Atualizando/obtendo token OneDrive silenciosamente...")
                result = self.app.acquire_token_silent(
                    self.scopes,
                    account=accounts[0],
                    force_refresh=force_refresh,
                )
                
            if not result:
                logger.info("Nenhum token válido encontrado. Iniciando Device Code Flow...")
                flow = self.app.initiate_device_flow(scopes=self.scopes)
                if "user_code" not in flow:
                    raise ValueError("Falha ao iniciar Device Flow: %s" % flow)
                    
                print(flow["message"])
                result = self.app.acquire_token_by_device_flow(flow)
                
            if "access_token" in result:
                self.access_token = result["access_token"]
                self._token_expires_at = time.time() + int(result.get("expires_in", 3600))
                with open(self.cache_file, "w") as f:
                    f.write(self.token_cache.serialize())
                logger.info("✅ OneDrive autenticado com sucesso.")
            else:
                raise Exception("Falha na autenticação: " + str(result.get("error_description", result)))

    @property
    def headers(self) -> Dict[str, str]:
        if not self.access_token or time.time() >= (self._token_expires_at - 300):
            self.authenticate()
        return {"Authorization": f"Bearer {self.access_token}"}

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        """Executa requisição HTTP com renovação automática de token em caso de 401."""
        extra_headers = kwargs.pop("headers", {})
        req_headers = self.headers.copy()
        req_headers.update(extra_headers)
        response = requests.request(method, url, headers=req_headers, **kwargs)

        if response.status_code == 401:
            logger.warning("Token OneDrive expirado (401). Renovando e tentando novamente...")
            self.authenticate(force_refresh=True)
            req_headers = self.headers.copy()
            req_headers.update(extra_headers)
            response = requests.request(method, url, headers=req_headers, **kwargs)

        return response

    def get_file_list(self, path_id: str = "A9BCF86E0D3403C2!367937") -> List[Dict[str, Any]]:
        """List all items in the given folder."""
        url = f"{self.base_url}/me/drive/items/{path_id}/children"
        result = []
        
        while url:
            response = self._request("GET", url)
            response.raise_for_status()
            data = response.json()
            result.extend(data.get("value", []))
            url = data.get("@odata.nextLink")
            
        return result

    def get_item(self, item_id: str) -> Dict[str, Any]:
        """Obtém os detalhes e metadados de um item específico por seu ID."""
        url = f"{self.base_url}/me/drive/items/{item_id}"
        response = self._request("GET", url)
        response.raise_for_status()
        return response.json()

    def get_folder_children(self, folder_id: str, filter_name: str = None) -> List[Dict[str, Any]]:
        url = f"{self.base_url}/me/drive/items/{folder_id}/children"
        all_children = []
        
        while url:
            response = self._request("GET", url)
            response.raise_for_status()
            data = response.json()
            all_children.extend(data.get("value", []))
            url = data.get("@odata.nextLink")
            
        if filter_name:
            all_children = [c for c in all_children if c.get("name") == filter_name]
            
        return all_children

    def download_file(self, file_id: str) -> bytes:
        """Download file content by its ID."""
        url = f"{self.base_url}/me/drive/items/{file_id}/content"
        response = self._request("GET", url, allow_redirects=True)
        response.raise_for_status()
        return response.content

    AUDIO_EXTENSIONS = (
        ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".aiff", ".wma"
    )

    def get_renders(self, folder_id: str) -> Dict[str, bytes]:
        """Extrai os arquivos de áudio de render da pasta '1 _ Renders'."""
        subfolders = self.get_folder_children(folder_id, filter_name="1 _ Renders")
        if not subfolders:
            raise FileNotFoundError(f"Pasta '1 _ Renders' não encontrada no id {folder_id}")
            
        renders_folder_id = subfolders[0]["id"]
        files = self.get_folder_children(renders_folder_id)
        
        downloaded = {}
        for file in files:
            file_id = file["id"]
            file_name = file["name"]
            file_size = file.get("size", 0)

            # Ignora subpastas se houver
            if "folder" in file:
                continue

            # Ignora arquivos que não são formatos de áudio (ex: .html, .DS_Store, txt, etc.)
            if not file_name.lower().endswith(self.AUDIO_EXTENSIONS):
                logger.info(f"Ignorando arquivo não suportado em '1 _ Renders': {file_name}")
                continue
            
            if file_size > 49.5 * 1024 * 1024:
                logger.warning(
                    f"⚠️ {file_name} é grande ({file_size / 1024 / 1024:.1f} MB). "
                    f"Será comprimido antes do envio."
                )
                
            logger.info(f"Baixando {file_name}...")
            content = self.download_file(file_id)
            downloaded[file_name] = content
            
        return downloaded

    def get_rpp_file(self, folder_id: str) -> tuple[str, bytes] | tuple[None, None]:
        """Busca o arquivo .rpp no diretório pai da pasta '1 _ Renders' (folder_id)."""
        files = self.get_folder_children(folder_id)
        for file in files:
            file_name = file["name"]
            if file_name.lower().endswith(".rpp"):
                logger.info(f"Encontrado arquivo Reaper: {file_name}. Baixando...")
                content = self.download_file(file["id"])
                return file_name, content
        return None, None

    def rename_item(self, item_id: str, new_name: str) -> None:
        """Rename an item in OneDrive."""
        url = f"{self.base_url}/me/drive/items/{item_id}"
        payload = {"name": new_name}
        response = self._request("PATCH", url, json=payload)
        response.raise_for_status()

    def get_or_create_folder(self, folder_name: str, parent_id: str = "A9BCF86E0D3403C2!367937") -> str:
        """Obtém o ID da pasta, ou a cria se não existir."""
        children = self.get_folder_children(parent_id, filter_name=folder_name)
        if children:
            return children[0]["id"]
            
        # Criar a pasta
        url = f"{self.base_url}/me/drive/items/{parent_id}/children"
        payload = {
            "name": folder_name,
            "folder": {},
            "@microsoft.graph.conflictBehavior": "rename"
        }
        response = self._request("POST", url, json=payload)
        response.raise_for_status()
        return response.json()["id"]

    def upload_txt_file(self, filename: str, content: str, parent_id: str = "A9BCF86E0D3403C2!367937") -> str:
        """
        Faz upload de um arquivo .txt e retorna o webUrl do item.
        """
        folder_id = self.get_or_create_folder("mapas", parent_id=parent_id)
        
        url = f"{self.base_url}/me/drive/items/{folder_id}:/{filename}:/content"
        response = self._request(
            "PUT",
            url,
            headers={"Content-Type": "text/plain; charset=utf-8"},
            data=content.encode("utf-8"),
        )
        response.raise_for_status()
        
        data = response.json()
        return data.get("webUrl", "")

    def upload_json_file(self, filename: str, content: str, parent_id: str = "A9BCF86E0D3403C2!367937") -> str:
        """
        Faz upload de um arquivo .json e retorna o webUrl do item.
        """
        folder_id = self.get_or_create_folder("mapas", parent_id=parent_id)
        
        url = f"{self.base_url}/me/drive/items/{folder_id}:/{filename}:/content"
        response = self._request(
            "PUT",
            url,
            headers={"Content-Type": "application/json; charset=utf-8"},
            data=content.encode("utf-8"),
        )
        response.raise_for_status()
        
        data = response.json()
        return data.get("webUrl", "")

    def upload_file(self, filename: str, content: bytes, folder_id: str) -> str:
        """
        Faz upload de um arquivo arbitrário para um folder_id específico.
        Suporta arquivos pequenos (via PUT direto) e arquivos grandes (via createUploadSession).
        """
        # Se for menor que 4MB, faz upload simples direto
        if len(content) < 4 * 1024 * 1024:
            url = f"{self.base_url}/me/drive/items/{folder_id}:/{filename}:/content"
            response = self._request(
                "PUT",
                url,
                headers={"Content-Type": "application/octet-stream"},
                data=content,
            )
            response.raise_for_status()
            data = response.json()
            return data.get("webUrl", "")

        # Para arquivos >= 4MB, cria sessão de upload chunked
        create_session_url = f"{self.base_url}/me/drive/items/{folder_id}:/{filename}:/createUploadSession"
        session_resp = self._request(
            "POST",
            create_session_url,
            json={"item": {"@microsoft.graph.conflictBehavior": "replace"}},
        )
        session_resp.raise_for_status()
        upload_url = session_resp.json()["uploadUrl"]

        chunk_size = 10 * 1024 * 1024 # 10 MB por chunk
        total_size = len(content)
        start = 0

        while start < total_size:
            end = min(start + chunk_size, total_size)
            chunk = content[start:end]
            headers = {
                "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {start}-{end - 1}/{total_size}"
            }
            res = requests.put(upload_url, headers=headers, data=chunk)
            if res.status_code in (200, 201):
                return res.json().get("webUrl", "")
            elif res.status_code == 202:
                start = end
            else:
                res.raise_for_status()

        return ""

