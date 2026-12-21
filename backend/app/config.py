from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT_DIR / ".env", extra="ignore")

    postgres_db: str
    postgres_user: str
    postgres_password: str
    db_host: str = "localhost"
    db_port: int | None = None
    postgres_port: int = 5432

    log_level: str = "INFO"

    upload_dir: Path = Path("/data/uploads")
    max_upload_mb: int = 5
    max_documents_per_course: int = 10
    min_text_chars: int = 50

    chunk_target_words: int = 600
    chunk_max_words: int = 1000
    chunk_min_words: int = 120

    # Нарезка с помощью LLM: размер окна и предел длины фрагмента в символах
    llm_window_paragraphs: int = 10
    llm_window_chars: int = 3500
    llm_max_chunk_chars: int = 1000

    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    embedding_dims: int = 384
    embedding_cache_dir: Path = Path("/data/fastembed")
    chunk_similarity_threshold: float = 0.8
    # Поиск фрагментов для «раздела по теме» (cosine к embedding темы)
    topic_search_top_k: int = 8
    topic_search_min_score: float = 0.35

    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str = ""
    llm_model: str = "openai/gpt-oss-20b"
    llm_fallback_model: str = ""

    # Yandex Cloud: если задана YANDEX_CLOUD_MODEL, она используется как основная модель
    yandex_cloud_folder: str = ""
    yandex_cloud_api_key: str = ""
    yandex_cloud_model: str = ""
    yandex_cloud_base_url: str = "https://ai.api.cloud.yandex.net/v1"

    llm_temperature: float = 0.3  
    llm_max_tokens: int = 8192 
    llm_timeout_s: float = 120  
    llm_json_attempts: int = 2  
    llm_json_mode: bool = True  
    llm_reasoning_effort: str = "" 

    # Лимиты бесплатного тарифа
    llm_min_interval_s: float = 2.0
    llm_rate_limit_retries: int = 3
    llm_rate_limit_max_wait_s: float = 60
    llm_max_input_chars: int = 12000  

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def use_yandex(self) -> bool:
        """Yandex — основная модель, если указано название модели Yandex."""
        return bool(self.yandex_cloud_model.strip())

    @property
    def active_llm_base_url(self) -> str:
        if self.use_yandex:
            return self.yandex_cloud_base_url.strip() or "https://ai.api.cloud.yandex.net/v1"
        return self.llm_base_url

    @property
    def active_llm_api_key(self) -> str:
        if self.use_yandex:
            return self.yandex_cloud_api_key.strip()
        return self.llm_api_key

    @property
    def active_llm_model(self) -> str:
        if not self.use_yandex:
            return self.llm_model
        model = self.yandex_cloud_model.strip()
        if "://" in model:
            return model
        folder = self.yandex_cloud_folder.strip()
        if folder:
            return f"gpt://{folder}/{model.lstrip('/')}"
        return model

    @property
    def active_llm_key_name(self) -> str:
        return "YANDEX_CLOUD_API_KEY" if self.use_yandex else "LLM_API_KEY"
    
    @property
    def database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.db_host,
            port=self.db_port or self.postgres_port,
            database=self.postgres_db,
        )


settings = Settings()
