import io
import logging
from pathlib import Path
from zipfile import ZipFile
from docx import Document
from pypdf import PdfReader
from app.aws import client, embed
from app.vector import upsert
from app.config import settings
from app.db import connection, audit
from app.observability import trace, initialize

initialize()

logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
log=logging.getLogger('atlas.worker')

def parse(blob:bytes, suffix:str):
    suffix = suffix.lower()
    if suffix not in {'.pdf', '.docx', '.txt', '.md'}:
        raise ValueError('Unsupported document type')
    if suffix=='.pdf':
        reader=PdfReader(io.BytesIO(blob))
        pages = []
        text_bytes = 0
        for i, page in enumerate(reader.pages):
            text = page.extract_text() or ''
            text_bytes += len(text.encode('utf-8'))
            if text_bytes > settings().max_upload_bytes:
                raise ValueError('Extracted text too large')
            pages.append((i+1, text))
        return pages
    if suffix=='.docx':
        with ZipFile(io.BytesIO(blob)) as archive:
            if sum(item.file_size for item in archive.infolist()) > settings().max_upload_bytes:
                raise ValueError('Expanded DOCX too large')
        doc=Document(io.BytesIO(blob))
        texts = [p.text for p in doc.paragraphs]
        texts.extend(cell.text for table in doc.tables for row in table.rows for cell in row.cells)
        return [(1,'\n'.join(texts))]
    return [(1,blob.decode('utf-8'))]

def chunks(text, size=1200, overlap=180):
    if size <= 0 or overlap < 0 or overlap >= size:
        raise ValueError('Chunk size must be positive and overlap smaller than size')
    text=' '.join(text.split())
    pos=0
    while pos<len(text):
        yield text[pos:pos+size]
        if pos+size>=len(text): break
        pos+=size-overlap

@trace("process_s3_key")
def process_s3_key(key):
    s = settings()

    with connection() as conn:
        doc = conn.execute('SELECT * FROM documents WHERE s3_key=%s FOR UPDATE', (key,)).fetchone()

        if not doc:
            raise ValueError('Document not found')
        if doc['status'] not in ('pending', 'failed'):
            return doc['status']

        conn.execute(
            "UPDATE documents SET status='processing' WHERE id=%s",
            (doc['id'],)
        )

    try:
        obj = client('s3').get_object(Bucket=s.s3_bucket,Key=key)

        try:
            if obj['ContentLength'] > s.max_upload_bytes:
                raise ValueError('Upload too large')
            blob = obj['Body'].read(s.max_upload_bytes + 1)
        finally:
            obj['Body'].close()

        if len(blob) > s.max_upload_bytes:
            raise ValueError('Upload too large')

        if (Path(key).suffix.lower() == '.pdf' and not blob.startswith(b'%PDF')):
            raise ValueError('Invalid PDF')

        pages = parse(blob, Path(key).suffix.lower())

        vectors = []
        chunk_count = 0
        text_bytes = 0

        for page, text in pages:
            text_bytes += len(text.encode('utf-8'))
            if text_bytes > s.max_upload_bytes:
                raise ValueError('Extracted text too large')
            for part in chunks(text):
                vectors.append({
                    'id': f'{doc["id"]}:{doc["current_version"]}:{chunk_count}',
                    'values': embed(part),
                    'metadata': {
                        'document_id': str(doc['id']),
                        'version': doc['current_version'],
                        'chunk_index': chunk_count,
                        'title': doc['title'],
                        'page': page,
                        'text': part,
                        'owner_sub': doc['owner_sub'],
                        'allowed_groups': doc['allowed_groups']
                    }
                })
                chunk_count += 1
                if len(vectors) >= 50:
                    upsert(doc['organization_id'], vectors)
                    vectors = []

        if not chunk_count:
            raise ValueError('No extractable text; scanned PDFs need Textract OCR')
        if vectors:
            upsert(doc['organization_id'], vectors)

        # Remove trailing chunks left by an earlier failed attempt for this version.
        # Stale Pinecone IDs are excluded by the authoritative retrieval check.
        with connection() as conn:
            conn.execute(
                "DELETE FROM document_chunks WHERE document_id=%s AND organization_id=%s "
                "AND version=%s AND chunk_index >= %s",
                (doc['id'], doc['organization_id'], doc['current_version'], chunk_count)
            )
            conn.execute("UPDATE documents SET status='ready' WHERE id=%s",(doc['id'],))

            audit(conn,doc['owner_sub'],
                str(doc['organization_id']),
                'ingest_ready',
                {
                    'document_id': str(doc['id']),
                    'chunks': chunk_count
                }
            )

        log.info('Ingested document %s chunks=%d',doc['id'],chunk_count)
        return 'ready'

    except Exception:
        log.exception('Ingestion failed for key %s', key)

        try:
            with connection() as conn:
                conn.execute("UPDATE documents SET status='failed' WHERE id=%s",(doc['id'],))
                audit(conn, doc['owner_sub'], str(doc['organization_id']), 'ingest_failed',
                      {'document_id': str(doc['id'])})
        except Exception as status_exc:
            log.error('Could not record failed ingestion (%s)', type(status_exc).__name__)
        raise
