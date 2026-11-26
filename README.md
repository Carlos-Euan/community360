# COMMUNITY 360 — ETL, API y dashboard analítico

Este repositorio integra el procesamiento ETL de COMMUNITY 360 con una aplicación web que consulta **DataStax Astra DB** mediante la Data API.

El modelado de la **Fase 1** está en [docs/fase1_modelado.md](docs/fase1_modelado.md). Las fases 2 a 6 incluyen ETL, autenticación, API REST, WebSockets y dashboard. Las validaciones automatizadas son locales; las operaciones reales de Astra requieren credenciales válidas y se ejecutan únicamente cuando se inicia la aplicación o el pipeline.

---

## 1. Estructura del Proyecto

La estructura de carpetas y archivos dentro del módulo `ETL/` está organizada de manera modular:

```text
ETL/
├── .env                              # Variables de entorno reales (excluido de git)
├── .env.example                      # Plantilla de configuración de entorno
├── .gitignore                        # Reglas de exclusión para control de versiones
├── requirements.txt                  # Dependencias de Python requeridas
├── etl_community360.py               # Script principal del proceso ETL
├── README.md                         # Documentación técnica y evidencias
├── data/
│   ├── originales/                   # Archivos CSV crudos de entrada
│   │   ├── comunidad_virtual_usuarios.csv
│   │   └── comunidad_virtual_1000_interacciones.csv
│   ├── procesados/                   # Datos depurados y normalizados
│   │   ├── usuarios_limpios.csv
│   │   └── interacciones_limpias.csv
│   └── cuarentena/                   # Registros aislados que violan integridad
│       └── interacciones_huerfanas_cuarentena.csv
└── reports/
    └── reporte_auditoria.json        # Reporte integral de métricas y validaciones
```

---

## 2. Reglas de Negocio y Limpieza Implementadas

| # | Regla | Implementación y Justificación Técnica |
|---|-------|---------------------------------------|
| **1** | **Detección de Duplicados** | Validación exhaustiva mediante conjuntos en memoria sobre `id_usuario`, `alias` e `id_interaccion`. En los datasets analizados no se encontraron duplicados (0 colisiones). |
| **2** | **Normalización de Nulos** | Estandarización de cadenas vacías, valores literales `"null"`, `"none"`, `"nan"` a valores nulos estructurados (`None` en Python / `null` en JSON). |
| **3** | **Estandarización de Fechas** | Conversión de fechas de usuarios en formato latino `DD/MM/YYYY` a estándar internacional ISO-8601 `YYYY-MM-DD`. Timestamps de interacciones preservados en estándar UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`). |
| **4** | **Arreglos de Etiquetas** | Conversión de cadenas multivaluadas delimitadas por barra vertical (`"arte\|musica"`) a listas de cadenas nativas `["arte", "musica"]` para Astra DB. Registros sin etiquetas se normalizan como lista vacía `[]`. |
| **5** | **Validación de Tipos** | Conversión estricta de tipos de datos: enteros (`mensajes_30d`, `reacciones_30d`, `eventos_asistidos`, `comisiones_compradas`, `longitud_texto`, `reacciones_recibidas`), decimales flotantes (`sentimiento_promedio`, `sentimiento`, `latitud`, `longitud`) y booleanos estandarizados (`es_artista`, `consentimiento_datos`). |
| **6** | **Integridad Referencial** | Validación de clave foránea lógica: cada `id_usuario` presente en una interacción debe existir previamente en la colección de usuarios válidos. |
| **7** | **Aislamiento en Cuarentena** | **793 interacciones** pertenecen a usuarios inexistentes en el dataset de usuarios. Ningún registro huérfano es cargado a Astra DB; todos fueron aislados en `interacciones_huerfanas_cuarentena.csv` con la causa documentada. |
| **8** | **Cumplimiento de Privacidad (RGPD)** | Cuando `consentimiento_datos == false` (**171 usuarios**), se eliminan de forma irrecuperable y estricta todos sus datos geográficos: `pais`, `estado`, `ciudad`, `latitud`, `longitud` y `zona_horaria`. |
| **9** | **Inmutabilidad y Linaje** | No se inventaron registros ficticios ni se modificaron nombres de atributos aprobados en la Fase 1. Se preservaron los identificadores unívocos de negocio (`id_usuario`, `id_interaccion`) como claves de documento (`_id`). |

---

## 3. Configuración de Conexión a Astra DB

El pipeline utiliza la **Data API** de Astra DB (arquitectura REST/JSON sobre Apache Cassandra).

### Variables de Entorno (`.env`)

Crea un archivo `.env` en la raíz de la carpeta `ETL/` basándote en `.env.example`:

```env
ASTRA_DB_APPLICATION_TOKEN=AstraCS:tu_token_aqui
ASTRA_DB_API_ENDPOINT=https://tu-database-id-region.apps.astra.datastax.com
ASTRA_DB_KEYSPACE=community360
```

> **Aviso de Seguridad:** El archivo `.env` está expresamente incluido en `.gitignore` para garantizar que tokens y endpoints privados nunca se expongan en repositorios públicos.

---

## 4. Instrucciones de Ejecución

### Prerrequisitos
- Python 3.10 o superior instalado.
- Conexión a internet para comunicarse con Astra DB.

### Instalación de dependencias
```bash
pip install -r requirements.txt
```

### Ejecutar la aplicación web

Desde PowerShell, en la carpeta `ETL/`, asegúrate de tener `SESSION_SECRET` configurado en `.env` (o en la sesión actual) y arranca la API con el dashboard:

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Abre `http://127.0.0.1:8000/login`.

El acceso está restringido exclusivamente a cuentas de administrador (`role="admin"`) almacenadas en la colección `auth_users` con hashes `scrypt` (contraseña mínima de 8 caracteres). Para aprovisionar una nueva cuenta administradora desde la terminal, ejecuta `python -m app.create_admin`; el programa solicita la contraseña sin mostrarla.

### Endpoints REST y WebSocket (Fases 3, 4 y 5)

| Método / Ruta | Acceso | Descripción |
|---|---|---|
| `GET /health` | Público | Verificación de salud (`{"status":"ok"}`) para plataformas de despliegue web. |
| `POST /api/auth/login` | Público (solo `admin`) | Valida usuario y contraseña `admin` contra `auth_users` y crea sesión segura + Bearer token. |
| `POST /api/auth/logout` | `admin` | Cierra la sesión activa (`204`). |
| `GET /api/auth/me` | `admin` | Devuelve usuario y rol `admin` de la sesión actual. |
| `GET /api/analytics` | `admin` | Calcula métricas históricas y agregaciones desde Astra DB (acepta filtros `estatus`, `plataforma`, `especie`, `interes`, `rango_edad`, `pais`, `es_artista`, `canal`, `tema`, `tipo`, `dispositivo`, `sentiment`, `month`, `q`). |
| `GET /api/dashboard/overview` | `admin` | Devuelve métricas completas, directorio saneado, interacciones y resumen de auditoría para el dashboard. |
| `GET /api/users` | `admin` | Lista y busca usuarios (`q`, `estatus`, `plataforma`, `especie`, `interes`, `rango_edad`, `pais`, `es_artista`, `consent`) con anonimización RGPD estricta. |
| `GET /api/audit` | `admin` | Expone el resumen verificado de auditoría ETL y cumplimiento RGPD (sin credenciales ni endpoint privado). |
| `GET /api/interactions` | `admin` | Lista y filtra interacciones paginadas (`limit`, `offset`, `q`, `canal`, `tema`, `tipo`, `dispositivo`, `sentiment`, `month`, `weekday`, `hour`, `id_usuario`). |
| `GET /api/interactions/{id}` | `admin` | Consulta una interacción específica por `_id`. |
| `POST /api/interactions` | `admin` | Crea una nueva interacción validando existencia de `id_usuario`, aplicando RGPD y notificando vía `/ws`. |
| `PATCH` / `PUT /api/interactions/{id}` | `admin` | Actualiza parcial o totalmente una interacción existente y notifica vía `/ws`. |
| `DELETE /api/interactions/{id}` | `admin` | Elimina una interacción existente (`204`) y notifica vía `/ws`. |
| `WS /ws` | Autenticado | Canal bidireccional (cookie de sesión, Bearer o `?token=`) que emite eventos `ws.connected`, `interaction.created`, `interaction.updated` e `interaction.deleted` con detalle JSON saneado por RGPD. |

### Demostración en vivo con Postman (REST + WebSockets)

Importa la colección [docs/Community360_Postman_Collection.json](docs/Community360_Postman_Collection.json) en Postman:

1. Ejecuta **1. Auth - Login Admin** (`POST /api/auth/login`): guarda la cookie de sesión y el `access_token` en `{{token}}`.
2. Abre una pestaña **WebSocket Request** en Postman hacia `ws://127.0.0.1:8000/ws?token={{token}}` y pulsa **Connect** (recibirás `{"type": "ws.connected", ...}`; también responde `ws.pong` si envías `"ping"`).
3. En otra pestaña de Postman, ejecuta **POST**, **PATCH**, **PUT** o **DELETE** en `/api/interactions`: verás el evento JSON en tiempo real tanto en Postman como en el dashboard abierto sin recargar la página.

### Despliegue en Hosting Web (Render / Railway / Docker / VPS)

El directorio `ETL/` incluye [Procfile](Procfile) y [Dockerfile](Dockerfile) listos para producción sobre `0.0.0.0:$PORT`:

1. Sube la carpeta `ETL/` (sin `.env`, protegido por `.gitignore`).
2. Configura las variables de entorno en tu proveedor:
   - `ASTRA_DB_APPLICATION_TOKEN`
   - `ASTRA_DB_API_ENDPOINT`
   - `ASTRA_DB_KEYSPACE=community360`
   - `SESSION_SECRET` (mínimo 32 caracteres aleatorios)
   - `SESSION_COOKIE_SECURE=true` (en producción con HTTPS)
3. Comando de arranque: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips=*` (o usa directamente el `Dockerfile`).

### Definición Matemática de Indicadores (Fase 6)

Calculados dinámicamente en `app/analytics.py` sobre los conjuntos reales $U$ (usuarios) e $I$ (interacciones):

- **Total de usuarios:** $|U|$
- **Participación activa y porcentaje:** $|U_{\text{act}}| = |\{u \in U : \text{estatus}(u) = \text{"activo"}\}|$, proporción $\frac{|U_{\text{act}}|}{|U|} \times 100\%$
- **Usuarios en riesgo y porcentaje:** $|U_{\text{riesgo}}| = |\{u \in U : \text{estatus}(u) = \text{"en\_riesgo"}\}|$, proporción $\frac{|U_{\text{riesgo}}|}{|U|} \times 100\%$
- **Total de interacciones:** $|I|$
- **Sentimiento promedio:** $\bar{s} = \frac{1}{|I_s|} \sum_{i \in I_s} \text{sentimiento}(i)$, donde $I_s = \{i \in I : \text{sentimiento}(i) \in [-1, 1]\}$ (`null` si $I_s = \emptyset$)
- **Distribuciones (`estatus`, `canal`, `tema`, `tipo`):** conteo de frecuencias absolutas $f_k = |\{x : \text{campo}(x) = k\}|$
- **Ritmo mensual:** agrupación por mes UTC $\text{YYYY-MM}$ sobre `timestamp`
- **Mapa de calor:** matriz $H \in \mathbb{Z}_{\ge 0}^{7 \times 24}$ donde $H_{d,h} = |\{i \in I : \text{día}_{\text{UTC}}(i) = d \land \text{hora}_{\text{UTC}}(i) = h\}|$

### Ejecutar el pipeline ETL completo
```bash
python etl_community360.py
```

El script ejecutará automáticamente los siguientes pasos:
1. Lectura y depuración del archivo de usuarios originales.
2. Aplicación de reglas de privacidad y exportación de `usuarios_limpios.csv`.
3. Lectura de interacciones, validación de integridad referencial, separación de interacciones válidas en `interacciones_limpias.csv` y aislamiento de interacciones huérfanas en `interacciones_huerfanas_cuarentena.csv`.
4. Creación y persistencia del reporte `reporte_auditoria.json`.
5. Creación automática e idempotente de las colecciones `usuarios` e `interacciones` en Astra DB.
6. Inserción por lotes (batches de 25 documentos) con reintentos automáticos.
7. Verificación de conteos y validación de consulta sobre usuarios sin consentimiento.

---

## 5. Resumen de Métricas Reales Obtenidas y Auditoría Exhaustiva

| Métrica | Cantidad | Estado / Destino |
|---------|----------|-----------------|
| **Usuarios originales recibidos** | **1,068** | `data/originales/comunidad_virtual_usuarios.csv` |
| **Usuarios válidos depurados** | **1,068** | `data/procesados/usuarios_limpios.csv` |
| **Usuarios con consentimiento activo** | **897** | Conservan geolocalización |
| **Usuarios sin consentimiento (RGPD)** | **171** | **Datos geográficos eliminados al 100%** |
| **Usuarios cargados y confirmados en Astra DB** | **1,068** | Colección `usuarios` (0 IDs faltantes) |
| **Interacciones originales recibidas** | **1,000** | `data/originales/comunidad_virtual_1000_interacciones.csv` |
| **Interacciones válidas (con usuario existente)** | **207** | `data/procesados/interacciones_limpias.csv` |
| **Interacciones cargadas y confirmadas en Astra DB** | **207** | Colección `interacciones` (0 IDs faltantes) |
| **Interacciones huérfanas rechazadas** | **793** | `data/cuarentena/interacciones_huerfanas_cuarentena.csv` |
| **Tasa de integridad referencial** | **20.70%** | Auditoría superada con aislamiento estricto |

### Investigación Técnica: Límite de `countDocuments` en Data API vs Recorrido Paginado

- **Causa de la discrepancia inicial:** El comando `countDocuments` de la Data API de Astra DB tiene fijado por diseño un **límite de seguridad de 1,000 documentos** para prevenir bloqueos por escaneos masivos en clústeres Cassandra.
- **Validación exhaustiva implementada:** Se implementó un recorrido completo de páginas mediante cursores (`nextPageState`), descargando y cotejando los 1,068 identificadores uno a uno.
- **Resultado:** **0 IDs faltantes**. Los 1,068 usuarios y las 207 interacciones residen íntegros en la base de datos.
- **Auditoría de Privacidad al 100%:** Se evaluaron individualmente los **171 usuarios** con `consentimiento_datos = false`. Se verificó que **el 100% (171/171)** tiene los campos `pais`, `estado`, `ciudad`, `latitud`, `longitud` y `zona_horaria` en `null` (0 violaciones).

---

## 6. Verificación de Consulta de Privacidad

Se ejecutó una consulta real sobre Astra DB para el usuario `U000004` (`consentimiento_datos: false`):

```json
{
  "_id": "U000004",
  "id_usuario": "U000004",
  "alias": "NeonKuma25",
  "fecha_ingreso": "2026-04-06",
  "pais": null,
  "estado": null,
  "ciudad": null,
  "latitud": null,
  "longitud": null,
  "zona_horaria": null,
  "consentimiento_datos": false,
  "estatus": "en_riesgo"
}
```

**Resultado:** Se comprueba de forma fidedigna que ningún dato geográfico reside en la base de datos para usuarios que no otorgaron consentimiento explícito.

---

## 7. Evidencias para la Entrega Universitaria

Para la sustentación de la Fase 2, se recomienda incluir las siguientes capturas de pantalla:

1. **Terminal con la ejecución de `etl_community360.py`**: Mostrando el log paso a paso, los porcentajes de avance y el resumen final de documentos insertados.
2. **Dashboard de DataStax Astra DB**: Mostrando la base de datos `community360` en estado **Active** con las colecciones `usuarios` e `interacciones`.
3. **Explorador de Datos (Data Explorer) en Astra DB**:
   - Colección `usuarios`: Vista con documentos cargados (total 1,068) y detalle del usuario `U000004` sin campos geográficos.
   - Colección `interacciones`: Vista con documentos cargados (total 207) y las etiquetas en formato de arreglo.
4. **Archivos Generados en el IDE**: Visualización del explorador de archivos mostrando las carpetas `data/procesados/`, `data/cuarentena/` y `reports/reporte_auditoria.json`.
