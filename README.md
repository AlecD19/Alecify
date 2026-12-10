# 🎧 Alecify — Automatización Inteligente de Spotify

Bot dockerizado en Python que organiza automáticamente tu biblioteca de **Me Gusta** en playlists temáticas, arma mixes contextuales según la hora del día y auto-aprende tus gustos musicales conforme agregas nuevos artistas.

## ✨ Características principales

* **Clasificación Multi-Playlist (`liked_sorter.py`):** Evalúa tus canciones guardadas cada 6 horas por artista, género (Spotify + MusicBrainz), normalización Unicode (sin problemas con acentos) y palabras clave en títulos.
* **Auto-Aprendizaje por Umbral (`>= 2` rolas):** Cuando guardas una segunda canción de un artista nuevo, el bot deduce su categoría automáticamente, lo guarda en memoria persistente y rescata retroactivamente la primera canción.
* **Mood DJ Contextual (`mood_dj.py`):**
  * `06:00 AM` — **Alec: Modo Gym** (tumbados, electrónica, rap épico, rock pesado y trap).
  * `10:00 PM` — **Alec: Modo Código / Madrugada** (dream pop, indie, lo-fi, ambient y bolero).
* **Radar Semanal & Limpieza:** Genera recomendaciones de estrenos cada viernes (`08:00 AM`) y elimina duplicados cada domingo (`04:00 AM`).
* **Tolerancia a Rate Limits:** Caché local en disco y manejo de ventanas `429` de la API de Spotify sin bloqueos.

## 🛠️ Stack Tecnológico

* **Lenguaje:** Python 3.11 (`asyncio`, `spotipy`, `tenacity`, `APScheduler`)
* **Persistencia:** SQLite + caché JSON persistente en volumen Docker
* **Infraestructura:** Docker & Docker Compose (desplegado 24/7 en servidor Debian)

## 🚀 Instalación rápida

1. Clona el repositorio y entra al directorio:
   ```bash
   git clone [https://github.com/TU_USUARIO/alecify.git](https://github.com/AlecD19/alecify.git)
   cd alecify

   Crea tu archivo .env a partir de .env.example con tus credenciales de Spotify for Developers:

Bash
cp .env.example .env
Levanta el contenedor en segundo plano:

Bash
docker compose up -d --build