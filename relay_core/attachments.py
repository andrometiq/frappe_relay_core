"""Private, bounded media bound to a permission-checked source conversation."""
import base64
import binascii
import os
import re
import frappe
from frappe.utils import get_datetime, now_datetime
from relay_core import file_limits, messaging, whatsapp
from relay_core.hub import MAX_WHATSAPP_DOWNLOAD_BYTES, HubError
from relay_core.hub_channels import hub_arguments

MEDIA_KINDS=('photo','image','video','audio','voice','document','animation')
# Meta keeps media received by webhook for 7 days and media the business uploaded for 30 days;
# after that the media ID no longer resolves.
WHATSAPP_MEDIA_DAYS=7
WHATSAPP_UPLOAD_DAYS=30


class MediaGone(frappe.ValidationError):
    http_status_code=410


class MediaExpired(MediaGone):
    pass


class MediaRetry(frappe.ValidationError):
    http_status_code=503


def is_media_expired(source):
    """Whether Meta has dropped the media of the message. sent_at is Meta's own time for the
    message, so it is the closest to when Meta stored the media; creation is later when projection waited."""
    days=WHATSAPP_MEDIA_DAYS if source.direction=='Incoming' else WHATSAPP_UPLOAD_DAYS
    return (now_datetime()-get_datetime(source.sent_at or source.creation)).days>=days


def whatsapp_media(source,channel,media_id,sticker=False):
    """Download received WhatsApp media and turn Hub rejections into readable reasons.

    ownership_verification stays a retry: it is the Hub's own lookup failing, not a fact about the media."""
    try:return whatsapp.client().media('WhatsApp',media_id,sticker=sticker,channel=hub_arguments(channel,{}).get('channel'))
    except HubError as error:check=error.metadata.get('error',{}).get('check')
    if check=='provider_metadata' and is_media_expired(source):
        frappe.throw('Media no longer available from WhatsApp',MediaExpired)
    if check=='ownership':frappe.throw('Media no longer available from WhatsApp',MediaGone)
    if check=='size':frappe.throw('Media is larger than the 16 MiB download limit',MediaGone)
    if check=='capacity':frappe.throw('Media downloads are busy. Try again shortly.',MediaRetry)
    frappe.throw('WhatsApp did not return this media. Try again.',MediaRetry)


def whatsapp_attachment(source,channel,media):
    """The bytes, type and name of received WhatsApp media `media` (its message_data media or template header)."""
    media_id=media.get('id')
    if not isinstance(media_id,str) or not re.fullmatch(r'[0-9]{1,100}',media_id):frappe.throw('Attachment reference is missing')
    result=whatsapp_media(source,channel,media_id)
    try:raw=base64.b64decode(result.get('content_base64',''),validate=True)
    except (ValueError,binascii.Error,TypeError):frappe.throw('Invalid attachment response')
    if not 1<=len(raw)<=MAX_WHATSAPP_DOWNLOAD_BYTES:frappe.throw('Attachment exceeds the 16 MiB download limit')
    return raw,result.get('content_type','application/octet-stream'),media.get('filename') or result.get('filename')


def template_media(data):
    """The image, video or document a template header sent, as its send parameter."""
    for component in (data.get('template') or {}).get('components') or []:
        if str(component.get('type')).lower()!='header':continue
        for parameter in component.get('parameters') or []:
            kind=parameter.get('type')
            if kind in ('image','video','document') and isinstance(parameter.get(kind),dict):return parameter[kind]
    return None


def file_content(name,source,limit=None):
    """A private file kept on the source message, at most limit bytes (get_max_bytes by default). The caller
    has checked the source, so File's owner-only sharing rule does not apply."""
    from relay_core.business_access import document_name
    document_name(name)
    file=frappe.get_doc('File',name)
    if not file.is_private or file.attached_to_doctype!='Relay Message' or file.attached_to_name!=source.name:
        frappe.throw('Attachment belongs to another conversation source',frappe.PermissionError)
    # No encodings: Frappe would decode a binary file that happens to read as windows-1250 into text.
    raw=file.get_content(encodings=())
    if error:=file_limits.size_error(len(raw),limit or file_limits.get_max_bytes(),'The attachment'):frappe.throw(error)
    return file,raw


def _request_file(field='file'):
    """Return an uploaded Werkzeug FileStorage from multipart FormData if present, else None."""
    try:
        req = getattr(frappe, 'request', None)
        files = getattr(req, 'files', None) if req is not None else None
        if files and hasattr(files, 'get'):
            return files.get(field)
    except RuntimeError:
        return None
    return None


def read_uploaded_file(uploaded, limit, subject='The attachment'):
    """Read bounded raw bytes from a multipart uploaded file without base64 overhead."""
    stream = getattr(uploaded, 'stream', None)
    raw = stream.read(limit + 1) if stream is not None else uploaded.read(limit + 1)
    if not isinstance(raw, (bytes, bytearray)):
        frappe.throw('Invalid file data')
    raw = bytes(raw)
    if error := file_limits.size_error(len(raw), limit, subject):
        frappe.throw(error)
    return raw


@frappe.whitelist(methods=['POST'])
def upload(message, filename=None, content_base64=None):
    source, channel, _ = messaging.readable_source(message)
    if channel.channel not in ('Telegram', 'Email', 'WhatsApp'):
        frappe.throw('This channel does not support attachments')
    uploaded = _request_file('file')
    if uploaded is not None and not filename:
        filename = os.path.basename(getattr(uploaded, 'filename', '') or '')
    if not isinstance(filename, str) or not 1 <= len(filename) <= 120 or any(ord(c) < 32 for c in filename) or any(c in filename for c in ('/', '\\', '"')):
        frappe.throw('Use a plain attachment filename of at most 120 characters')
    limit = file_limits.get_max_bytes()
    if uploaded is not None:
        raw = read_uploaded_file(uploaded, limit, 'The attachment')
    else:
        raw = file_limits.get_decoded_bytes(content_base64, limit, 'The attachment')
    from frappe.core.doctype.file.utils import get_content_hash
    # A repeated upload, such as a retried send, reuses the same file.
    name = frappe.db.get_value('File', {'attached_to_doctype': 'Relay Message', 'attached_to_name': source.name, 'is_private': 1,
                                        'file_name': filename, 'content_hash': get_content_hash(raw)}, 'name')
    name = name or save_attachment(filename, raw, source.name).name
    return {'name': name, 'filename': filename, 'size': len(raw)}


def private_file(filename,raw,doctype=None,name=None):
    """A private File holding raw byte for byte. Not file_manager.save_file: its File re-reads the written file
    and stores binary content that decodes as Windows-1252, such as a small PNG, as UTF-8 text."""
    return frappe.get_doc({'doctype':'File','file_name':filename,'attached_to_doctype':doctype,'attached_to_name':name,
                           'is_private':1,'content':raw}).insert(ignore_permissions=True)


def save_attachment(filename,raw,name,doctype='Relay Message'):
    """A private File on the document that keeps the chosen name. Frappe adds a hash suffix to a reused
    name on disk; only file_url carries it, so the name sent and downloaded stays the original."""
    file=private_file(filename,raw,doctype,name)
    if file.file_name!=filename:
        file.db_set('file_name',filename,update_modified=False)
    return file


def response(raw,mime,filename,download):
    from werkzeug.wrappers import Response
    # Never render active formats on the site's origin. PDF embeds are sandboxed
    # in the UI and get a restrictive response policy as a second boundary.
    safe={'image/jpeg','image/png','image/webp','image/gif','video/mp4','video/webm','audio/mpeg','audio/mp4','audio/ogg','audio/wav','audio/webm','application/ogg','application/pdf'}
    mime=mime.split(';')[0]
    inline=mime in safe and str(download)!='1'
    filename=re.sub(r'[^A-Za-z0-9._-]','_',filename or 'attachment')[:120]
    return Response(raw,content_type=mime if mime in safe else 'application/octet-stream',headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'none'; sandbox",'Content-Disposition':('inline' if inline else 'attachment')+'; filename="'+filename+'"'})


def archived_attachment(message,download=0):
    from relay_core.permissions import require_access, readable_contact
    require_access();messaging.validate_reference(message,'MSG')
    source=frappe.get_doc('Relay Message',message);source.check_permission('read')
    if source.get('legacy_triage'): require_access(configure=True)
    else: readable_contact(source.relay_contact)
    frappe.get_doc('Relay Channel',source.channel).check_permission('read')
    if not source.get('legacy_source'):return None
    data=messaging.object_value(source.message_data or {})
    if not data.get('attachment') or data.get('attachment_source')!=source.name:
        frappe.throw('This historical attachment was not available locally during import')
    file=frappe.get_doc('File',data['attachment'])
    if not file.is_private or file.attached_to_doctype!='Relay Message' or file.attached_to_name!=source.name:
        frappe.throw('Attachment belongs to another conversation source',frappe.PermissionError)
    if str(file.file_url).startswith(('/private/files/', '/files/')) and not os.path.isfile(file.get_full_path()):
        frappe.throw('This historical attachment was not copied to this site', frappe.DoesNotExistError)
    from relay_core.legacy_media import source_file, CHUNK
    def chunks():
        with source_file(file, source_checked=True) as stream:
            while chunk := stream.read(CHUNK):
                yield chunk
    import mimetypes
    return response(chunks(),mimetypes.guess_type(file.file_name)[0] or 'application/octet-stream',file.file_name,download)


@frappe.whitelist(methods=['GET'])
def read(message,download=0,index=None):
    if frappe.db.get_value('Relay Message',message,'legacy_source'):
        return archived_attachment(message,download)
    source,channel,_=messaging.readable_source(message)
    data=messaging.object_value(source.message_data or {})
    if channel.channel=='Email' and index is not None:
        metadata=(data.get('email') or {}).get('attachments') or []
        if isinstance(index,bool) or not str(index).isdigit() or not 0<=int(index)<len(metadata) or int(index)>=8:frappe.throw('Invalid attachment index')
        local=(data.get('email') or {}).get('local_attachments') or []
        if local:
            original,original_channel,_=messaging.readable_source(data['email'].get('attachment_source'))
            if original.relay_contact!=source.relay_contact or original_channel.name!=channel.name:frappe.throw('Attachment is not accessible',frappe.PermissionError)
            file,raw=file_content(local[int(index)],original)
            import mimetypes
            return response(raw,mimetypes.guess_type(file.file_name)[0] or 'application/octet-stream',file.file_name,download)
        result=whatsapp.client().call_tool('email.attachment',hub_arguments(channel,{'provider_id':source.provider_id,'index':int(index)}))
        try:raw=base64.b64decode(result.get('content_base64',''),validate=True)
        except (ValueError,binascii.Error,TypeError):frappe.throw('Invalid attachment response')
        if error:=file_limits.size_error(len(raw),file_limits.get_max_bytes(),'The attachment'):frappe.throw(error)
        return response(raw,result.get('content_type','application/octet-stream'),result.get('filename'),download)
    header=template_media(data)
    if source.message_type not in MEDIA_KINDS and not header and not (data.get('template') or {}).get('document'):
        frappe.throw('This message has no supported attachment')
    if data.get('attachment'):
        original,original_channel,_=messaging.readable_source(data.get('attachment_source'))
        if original.relay_contact!=source.relay_contact or original_channel.name!=channel.name:frappe.throw('Attachment is not accessible',frappe.PermissionError)
        file,raw=file_content(data['attachment'],original,file_limits.get_received_max_bytes())
        import mimetypes
        return response(raw,mimetypes.guess_type(file.file_name)[0] or 'application/octet-stream',file.file_name,download)
    if header and data.get('campaign'):
        from relay_core.campaign_media import sent_header
        if kept:=sent_header(source,data['campaign']):
            import mimetypes
            filename,raw=kept
            return response(raw,mimetypes.guess_type(filename)[0] or 'application/octet-stream',filename,download)
    if channel.channel=='WhatsApp':
        return response(*whatsapp_attachment(source,channel,data.get('media') or header or {}),download)
    if channel.channel!='Telegram':frappe.throw('Remote attachment download is not available for this channel')
    media=data.get('media') or {};file_id=media.get('file_id')
    if not isinstance(file_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}',file_id):frappe.throw('Attachment reference is missing')
    result=whatsapp.client().call_tool('telegram.attachment',hub_arguments(channel,{'file_id':file_id}))
    try:raw=base64.b64decode(result.get('content_base64',''),validate=True)
    except (ValueError,binascii.Error,TypeError):frappe.throw('Invalid attachment response')
    if error:=file_limits.size_error(len(raw),file_limits.get_max_bytes(),'The attachment'):frappe.throw(error)
    return response(raw,result.get('content_type','application/octet-stream'),media.get('file_name') or result.get('filename'),download)
