import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, ConfigDict, Field

from .jobs import Busy, JobStore, process_job
from .media import MAX_BATCH_LINKS, MAX_BYTES, ROOT, MediaError, extract_url, extract_urls

EXTENSIONS = {'.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.mp3', '.m4a', '.wav', '.aac', '.ogg', '.flac'}


class GroupName(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=60)


class JobName(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    group_id: str | None = None
    group_ids: list[str] = Field(default_factory=list)


class LibraryAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected: dict[str, dict] | None = None
    ids: list[str] = Field(min_length=1)
    action: Literal['move', 'add_groups', 'remove_groups', 'trash', 'restore']
    group_id: str | None = None
    group_ids: list[str] = Field(default_factory=list)


class NonlexicalDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    transcript_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    intervals: list[dict[str, float]] = Field(min_length=1)
    basis: Literal['owner-confirmed-nonlexical']


class BatchInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: str = Field(min_length=1, max_length=65536)
    language: Literal['auto', 'zh', 'en', 'ja', 'ko'] = 'auto'
    analyze: bool = True


def create_app(data_dir: Path | None = None, worker=process_job, *, mobile: tuple[int, str, str] | None = None):
    store = JobStore(data_dir or ROOT / 'data' / 'jobs')
    token = secrets.token_urlsafe(32)

    @asynccontextmanager
    async def lifespan(app):
        yield
        store.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    allowed_hosts = ['localhost', '127.0.0.1', '[::1]']
    if mobile:
        allowed_hosts.append(mobile[1].partition(':')[0])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    @app.middleware('http')
    async def local_access(request: Request, call_next):
        host = request.headers.get('host', '')
        mobile_request = mobile is not None and (request.scope.get('server') or (None, None))[1] == mobile[0]
        if mobile_request:
            if (request.headers.getlist('host') != [mobile[1]]
                    or request.headers.getlist('tailscale-user-login') != [mobile[2]]):
                return JSONResponse({'detail': '請用同一帳號登入 Tailscale 後再開啟片語。'}, status_code=403)
        elif mobile and host.partition(':')[0] == mobile[1].partition(':')[0]:
            return JSONResponse({'detail': '請使用片語原本的本機網址。'}, status_code=403)
        if request.method in ('POST', 'DELETE', 'PUT', 'PATCH'):
            if not secrets.compare_digest(request.headers.get('X-Clip-Token', ''), token):
                return JSONResponse({'detail': '頁面驗證已失效，請重新整理後再試。'}, status_code=403)
            origin = request.headers.get('origin')
            # Support the observed port-stripped Origin only with forbidden
            # same-origin metadata, the exact loopback target, and the token.
            local_browser_origin = (
                request.url.scheme == 'http'
                and request.headers.get('host') == '127.0.0.1:8766'
                and origin == 'http://127.0.0.1'
                and request.headers.get('sec-fetch-site') == 'same-origin'
            )
            if mobile_request:
                if origin != f'https://{mobile[1]}':
                    return JSONResponse({'detail': '請從片語的手機 HTTPS 頁面操作。'}, status_code=403)
            elif origin and origin != f'{request.url.scheme}://{host}' and not local_browser_origin:
                return JSONResponse({'detail': '請從片語的本機頁面操作。'}, status_code=403)
            length = request.headers.get('content-length')
            if length and (not length.isdigit() or int(length) > MAX_BYTES + 1024 * 1024):
                return JSONResponse({'detail': '檔案上限為 500 MB。'}, status_code=413)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(MediaError)
    async def media_error(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=400)

    @app.exception_handler(Busy)
    async def busy_error(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=409)

    def get_job(job_id):
        try:
            return store.get(job_id)
        except KeyError:
            raise HTTPException(404, '找不到這項工作。')

    @app.get('/')
    def index():
        return FileResponse(ROOT / 'web' / 'index.html')

    @app.get('/api/config')
    def config():
        return {'app': 'cliptext', 'token': token, 'model_ready': (ROOT / 'data/models/whisper-small/config.json').exists(),
                'vision_ready': (ROOT / 'build/vision').exists(), 'max_bytes': MAX_BYTES, 'max_batch_links': MAX_BATCH_LINKS}

    @app.get('/api/jobs')
    def list_jobs():
        return store.listing()

    @app.exception_handler(KeyError)
    async def missing_library_item(request, exc):
        return JSONResponse({'detail': '找不到這筆影片或分組，請重新整理後再試。'}, status_code=404)

    @app.get('/api/library')
    def library():
        return store.library_state()

    @app.post('/api/groups', status_code=201)
    def create_group(body: GroupName):
        return store.create_group(body.name)

    @app.patch('/api/groups/{group_id}')
    def rename_group(group_id: str, body: GroupName):
        store.rename_group(group_id, body.name)
        return {'ok': True}

    @app.delete('/api/groups/{group_id}')
    def remove_group(group_id: str):
        store.remove_group(group_id)
        return {'ok': True}

    @app.post('/api/library/jobs')
    def manage_jobs(body: LibraryAction):
        if {'group_id', 'group_ids'} <= body.model_fields_set:
            raise MediaError('請使用一種分組格式，不要同時提交單組與多組。')
        if body.action == 'move' and 'group_ids' in body.model_fields_set:
            raise MediaError('多選分組請使用加入或移出分組操作。')
        if body.action in ('add_groups', 'remove_groups') and 'group_id' in body.model_fields_set:
            raise MediaError('多選分組請提交分組清單。')
        store.manage(body.ids, body.action, body.group_id, group_ids=body.group_ids, expected=body.expected)
        return {'ok': True}

    @app.post('/api/batches', status_code=202)
    def create_batch(body: BatchInput):
        urls = extract_urls(body.text)
        return store.enqueue(urls, body.language, body.analyze, worker)

    @app.post('/api/jobs', status_code=202)
    async def create_job(url: str = Form(''), language: str = Form('auto'), analyze: bool = Form(True), file: UploadFile | None = File(None), profile: Literal['standard', 'speech-repair'] = Form('standard')):
        if bool(url.strip()) == bool(file and file.filename):
            raise MediaError('請選擇一個影片檔案，或貼上影片連結，兩者擇一。')
        if language not in ('auto', 'zh', 'en', 'ja', 'ko'):
            raise MediaError('請選擇支援的語言。')
        clean_url = extract_url(url) if url.strip() else None
        filename = Path((file.filename or '').replace('\\', '/')).name if file else ''
        suffix = Path(filename).suffix.lower()
        if file and suffix not in EXTENSIONS:
            raise MediaError('請選擇 MP4、MOV、MKV、WebM 等影片，或 MP3、M4A、WAV 等音訊檔案。')
        if profile == 'speech-repair':
            assets = ['whisper-large-v3-turbo/config.json', 'whisper-large-v3-turbo/weights.safetensors', 'silero-vad.jit']
            if language != 'zh' or not all((ROOT / 'data/models' / name).is_file() for name in assets):
                raise MediaError('語音修復需要本機Turbo及人聲模型，並指定普通話。')
        job = store.reserve(filename[:200] or '網路影片', language, analyze)
        directory = store.directory / job['id']
        try:
            if profile == 'speech-repair':
                store.update(job['id'], speech_profile=profile)
            if file:
                path = directory / f'source{suffix}'
                size = 0
                with path.open('wb') as target:
                    while chunk := await file.read(1024 * 1024):
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise HTTPException(413, '檔案上限為 500 MB。')
                        target.write(chunk)
                if not size:
                    raise MediaError('這個檔案是空的，請重新選擇。')
                store.update(job['id'], source_file=path.name)
            else:
                store.update(job['id'], url=clean_url)
            store.submit(job['id'], worker)
        except BaseException:
            store.discard(job['id'])
            raise
        finally:
            if file:
                await file.close()
        return store.get(job['id'])

    @app.get('/api/jobs/{job_id}')
    def job_detail(job_id: str):
        return get_job(job_id)

    @app.post('/api/jobs/{job_id}/assess-machine')
    def assess_machine(job_id: str, body: NonlexicalDecision | None = None):
        get_job(job_id)
        from .complete_audio import assess_saved_repair
        return assess_saved_repair(store, job_id, body.model_dump() if body else None)

    @app.patch('/api/jobs/{job_id}')
    def rename_job(job_id: str, body: JobName):
        if {'group_id', 'group_ids'} <= body.model_fields_set:
            raise MediaError('請使用一種分組格式，不要同時提交單組與多組。')
        store.rename(job_id, body.title, group_id=body.group_id, move='group_id' in body.model_fields_set,
                     group_ids=body.group_ids if 'group_ids' in body.model_fields_set else None)
        return get_job(job_id)

    @app.post('/api/jobs/{job_id}/cancel')
    def cancel_job(job_id: str):
        get_job(job_id)
        store.cancel(job_id)
        return {'ok': True}

    @app.delete('/api/jobs/{job_id}')
    def delete_job(job_id: str):
        get_job(job_id)
        store.manage([job_id], 'trash')
        return {'ok': True}

    @app.get('/api/jobs/{job_id}/download/{kind}')
    def download(job_id: str, kind: str):
        job = get_job(job_id)
        filenames = {'video': job.get('source_file'), 'txt': 'transcript.txt', 'srt': 'transcript.srt', 'frames': 'frames.json'}
        name = filenames.get(kind)
        if not name or Path(name).name != name:
            raise HTTPException(404, '這個成果尚未產生。')
        path = store.directory / job_id / name
        if not path.is_file():
            raise HTTPException(404, '這個成果尚未產生。')
        safe_title = ''.join(c for c in Path(job['title']).stem if c not in '/\\\x00\r\n')[:100] or '片語'
        return FileResponse(path, filename=safe_title + path.suffix)

    @app.get('/api/jobs/{job_id}/frames/{index}')
    def frame(job_id: str, index: int):
        job = get_job(job_id)
        if not any(f['index'] == index for f in job['frames']):
            raise HTTPException(404, '找不到這張畫面。')
        path = store.directory / job_id / f'frame-{index}.jpg'
        if not path.is_file():
            raise HTTPException(404, '找不到這張畫面。')
        return FileResponse(path, media_type='image/jpeg')

    app.mount('/static', StaticFiles(directory=ROOT / 'web', check_dir=False), name='static')
    return app
