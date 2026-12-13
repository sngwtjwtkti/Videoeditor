FROM python:3.12-slim

# ffmpeg (Debian's build includes libass for burned-in captions) + fontconfig for the bundled fonts
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fontconfig libgl1 libglib2.0-0 libegl1 libgles2 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

# download the speech + face models at build time so the first upload is fast
RUN python -c "from engine.analyze import _face_detector; _face_detector(); \
from faster_whisper import WhisperModel; from engine.config import MODELS_DIR, WHISPER_MODEL; \
WhisperModel(WHISPER_MODEL, device='cpu', compute_type='int8', download_root=str(MODELS_DIR/'whisper'))"

EXPOSE 8000
CMD ["uvicorn", "server.app:app", "--host", "0.0.0.0", "--port", "8000"]
