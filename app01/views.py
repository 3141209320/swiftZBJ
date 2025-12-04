from django.shortcuts import render, HttpResponse, redirect
from django.http import JsonResponse, StreamingHttpResponse, HttpRequest
from django.core.paginator import Paginator

import requests
import json
import logging

# logger for temporary debugging
logger = logging.getLogger(__name__)

def index(request: HttpRequest):
    return render(request, 'index.html')

# 获取token，保存在django_session表中,方便每次访问API携带token
def get_token(username, password):
    data = {
        "auth": {
            "identity": {
                "methods": ["password"],
                "password": {
                    "user": {
                        "domain": {"name": "default"},
                        "name": username,
                        "password": password
                    }
                }
            },
            "scope": {
                "project": {
                    "domain": {"name": "default"},
                    "name": "admin"
                }
            }
        }
    }
    url = "http://192.168.25.225:5000/v3/auth/tokens"  # 调用OpenStack auth接口，接口地址为http://ip:5000/v3/auth/tokens
    headers = {"Content-Type": "application/json"}
    try:
        # 使用元组形式的timeout: (连接超时, 读取超时)
        # 连接超时5秒，读取超时30秒（OpenStack认证可能需要较长时间）
        code = requests.post(url, json=data, headers=headers, timeout=(5, 30))
        return code
    except requests.exceptions.Timeout as e:
        # 兼容旧版本requests：Timeout异常包含所有超时情况
        error_msg = str(e)
        logger.error(f"请求OpenStack认证服务超时: {error_msg}")
        # 根据错误信息判断是连接超时还是读取超时
        if 'Read timed out' in error_msg or 'read timeout' in error_msg.lower():
            timeout_type = "响应超时（已等待30秒）"
            timeout_reason = "可能原因：\n1. 服务器负载过高\n2. 网络延迟较大\n3. 认证服务处理较慢\n\n请稍后重试，或联系管理员检查服务状态"
        else:
            timeout_type = "连接超时"
            timeout_reason = "请检查：\n1. 网络连接是否正常\n2. OpenStack服务是否运行\n3. IP地址和端口是否正确"
        
        class MockResponse:
            def __init__(self, status, text_msg):
                self.status_code = status
                self.text = text_msg
                self.headers = {}
            def json(self):
                return {}
        return MockResponse(504, f"OpenStack认证服务{timeout_type}，{timeout_reason}\n\n错误详情: {error_msg}")
    except requests.exceptions.ConnectionError as e:
        logger.error(f"连接OpenStack认证服务失败: {str(e)}")
        class MockResponse:
            def __init__(self, status, text_msg):
                self.status_code = status
                self.text = text_msg
                self.headers = {}
            def json(self):
                return {}
        return MockResponse(503, f"无法连接到OpenStack认证服务 (192.168.25.225:5000)，请检查：\n1. 网络连接是否正常\n2. OpenStack服务是否运行\n3. IP地址和端口是否正确\n\n错误详情: {str(e)}")
    except requests.exceptions.RequestException as e:
        logger.error(f"请求OpenStack认证服务时发生错误: {str(e)}")
        class MockResponse:
            def __init__(self, status, text_msg):
                self.status_code = status
                self.text = text_msg
                self.headers = {}
            def json(self):
                return {}
        return MockResponse(502, f"请求OpenStack认证服务失败: {str(e)}")

def login(request: HttpRequest):
    if request.method == "POST":
        username = request.POST.get("u")
        passwd = request.POST.get("p")
        code = get_token(username, passwd)
        print(code.status_code)
        # 处理连接错误和超时错误
        if code.status_code in (503, 504, 502):
            error_msg = f"无法连接到OpenStack服务: {code.text}"
            return render(request, "index.html", {
                'login_error_msg': error_msg,
            })
        if code.status_code == 201:
            # 如果验证成功，将token保存在session中
            # 切记在python manage.py runserver运行项目前，先python manage.py migrate创建session表
            request.session['user'] = username
            request.session['token'] = code.headers.get("X-Subject-Token")
            # 从 Keystone token 响应中解析 Swift 存储地址（storage_url）
            try:
                token_body = code.json()
                storage_url = None
                for svc in token_body.get("token", {}).get("catalog", []):
                    if svc.get("type") == "object-store":
                        endpoints = svc.get("endpoints", [])
                        public = next((e for e in endpoints if e.get("interface") == "public"), None)
                        storage_url = (public or (endpoints[0] if endpoints else {})).get("url")
                        break
                if storage_url:
                    # 将 storage_url 中的 "controller" 替换为实际 IP 地址
                    storage_url = storage_url.replace("controller", "192.168.25.225")
                    request.session['storage_url'] = storage_url
                else:
                    return HttpResponse("未在 Keystone catalog 中找到 object-store endpoint，请检查服务目录与项目权限。", status=502)
            except Exception as e:
                return HttpResponse(f"解析 Keystone 响应失败：\n{str(e)}", status=502, content_type="text/plain; charset=utf-8")
            return redirect('/containers/')
        else:
            error_msg = "用户名或密码不正确，请重新登录"
            return render(request, "index.html", {
                'login_error_msg': error_msg,
            })
    else:
        # 如果不是POST请求，重定向回登录页面
        return redirect('/index/')

# 登录成功后，读取容器containers并分页显示
def containers(request: HttpRequest):
    # 检查是否已登录且有 token
    if 'token' not in request.session:
        return redirect('/index/')
    headers = {"X-Auth-Token": request.session['token']}
    storage_url = request.session.get('storage_url')
    if not storage_url:
        return HttpResponse("会话中缺少 storage_url，请重新登录。", status=401)
    url2 = f"{storage_url}?format=json"
    resp1 = requests.get(url2, headers=headers)

    # 非 200 直接显示错误详情，便于排查（认证失败、账户不对、URL 不通等）
    if resp1.status_code != 200:
        return HttpResponse(f"Swift 列表请求失败: {resp1.status_code}\n{resp1.text}", status=resp1.status_code, content_type="text/plain; charset=utf-8")

    # 安全解析 JSON
    try:
        resp2 = resp1.json()
    except ValueError:
        return HttpResponse(f"返回内容非 JSON：\n{resp1.text}", status=502, content_type="text/plain; charset=utf-8")

    # 获取每个容器的创建时间和最新统计信息
    for container in resp2:
        # 获取容器详细信息以获取创建时间和最新统计信息
        # HEAD 请求无需 ?format=json；保证直接请求容器以返回头信息
        container_url = f"{storage_url}/{container['name']}"
        container_info = requests.head(container_url, headers=headers)
        # 临时调试：记录容器 HEAD 返回的状态码和 headers（用于确认是否包含时间相关头）
        try:
            logger.info("Container headers for %s: status=%s, headers=%s", container['name'], container_info.status_code, dict(container_info.headers))
        except Exception:
            # 记录不能阻塞正常流程
            pass
        # Swift container HEAD may return 200 or 204; treat both as success for header reading
        if container_info.status_code in (200, 204):
            # 从 HEAD 响应中获取最新的对象数和大小（确保数据实时更新）
            obj_count = container_info.headers.get('X-Container-Object-Count')
            container_bytes = container_info.headers.get('X-Container-Bytes-Used')
            if obj_count is not None:
                try:
                    container['count'] = int(obj_count)
                except (ValueError, TypeError):
                    pass  # 保持原来的 count 值
            if container_bytes is not None:
                try:
                    container['bytes'] = int(container_bytes)
                except (ValueError, TypeError):
                    pass  # 保持原来的 bytes 值
            
            # 优先从 X-Put-Timestamp 读取创建时间；若不存在则回退到 X-Container-Meta-Created-At（我们在创建时会写入该 meta）
            ts_header = container_info.headers.get('X-Put-Timestamp') or container_info.headers.get('X-Container-Meta-Created-At')
            if ts_header:
                try:
                    import datetime
                    # 优先尝试把 header 解析为数字 epoch（支持带小数的字符串）
                    try:
                        ts_float = float(ts_header)
                        ts_sec = int(ts_float)
                        # 解析为 UTC 再转换为本地时区显示
                        container_dt = datetime.datetime.fromtimestamp(ts_sec, tz=datetime.timezone.utc).astimezone()
                        container['created_at'] = container_dt.strftime('%Y-%m-%d %H:%M:%S')
                    except ValueError:
                        # 不是数字，尝试解析 ISO 格式（如 2023-10-16T12:34:56Z 或 2023-10-16T12:34:56+00:00）
                        try:
                            iso = ts_header
                            # Python fromisoformat 不接受末尾的 Z 表示 UTC，替换为 +00:00
                            if iso.endswith('Z'):
                                iso = iso[:-1] + '+00:00'
                            dt = datetime.datetime.fromisoformat(iso)
                            # 若无 tzinfo，假定为 UTC；然后转换为本地时区
                            if dt.tzinfo is None:
                                dt = dt.replace(tzinfo=datetime.timezone.utc)
                            local_dt = dt.astimezone()
                            container['created_at'] = local_dt.strftime('%Y-%m-%d %H:%M:%S')
                        except Exception:
                            container['created_at'] = None
                except Exception:
                    container['created_at'] = None
            
            # 如果HEAD请求没有返回对象数，或者对象数为0但可能不准确，或者没有创建时间，手动获取对象列表来计算
            need_fetch_objects = (
                container.get('count') is None or container.get('count') == 0 or
                not container.get('created_at')
            )
            if need_fetch_objects:
                try:
                    objs_resp = requests.get(f"{storage_url}/{container['name']}?format=json", headers=headers, timeout=5)
                    if objs_resp.status_code == 200:
                        objs = objs_resp.json()
                        if isinstance(objs, list):
                            # 更新对象数（如果HEAD没有返回或为0，使用实际列表长度）
                            if container.get('count') is None or container.get('count') == 0:
                                container['count'] = len(objs)
                            
                            # 如果HEAD也没有返回大小或为0，计算总大小
                            if (container.get('bytes') is None or container.get('bytes') == 0) and len(objs) > 0:
                                total_bytes = sum(int(obj.get('bytes', 0)) for obj in objs)
                                if total_bytes > 0:
                                    container['bytes'] = total_bytes
                            
                            # 如果还没有创建时间，取第一个对象的 last_modified 作为近似创建时间
                            if not container.get('created_at') and len(objs) > 0:
                                first = objs[0]
                                lm = first.get('last_modified')
                                if lm:
                                    # 尝试解析 ISO 时间并转为 UTC 格式
                                    try:
                                        import datetime
                                        iso = lm
                                        if iso.endswith('Z'):
                                            iso = iso[:-1] + '+00:00'
                                        dt = datetime.datetime.fromisoformat(iso)
                                        if dt.tzinfo is None:
                                            dt = dt.replace(tzinfo=datetime.timezone.utc)
                                        local_dt = dt.astimezone()
                                        container['created_at'] = local_dt.strftime('%Y-%m-%d %H:%M:%S')
                                    except Exception:
                                        container['created_at'] = None
                except Exception:
                    # 如果获取失败，确保对象数至少为0
                    if container.get('count') is None:
                        container['count'] = 0
                    pass

    # 获取每页显示条数，默认为10
    per_page = int(request.GET.get('per_page', 10))
    if per_page not in [5, 10, 20, 50]:
        per_page = 10
    
    pages = Paginator(resp2, per_page)
    page_number = request.GET.get('page', 1)
    page = pages.get_page(page_number)
    
    # 计算统计信息
    total_containers = len(resp2)
    total_objects = sum(int(c.get('count', 0)) for c in resp2)
    total_bytes = sum(int(c.get('bytes', 0)) for c in resp2)
    
    # 获取用户名（从session中）
    username = request.session.get('user', '用户')
    
    return render(request, 'containers.html', {
        'resp1': page,
        'total_containers': total_containers,
        'total_objects': total_objects,
        'total_bytes': total_bytes,
        'per_page': per_page,
        'total_items': len(resp2),
        'username': username
    })

# 进入容器
def objects(request, data2):
    # 检查是否已登录且有 token
    if 'token' not in request.session:
        return redirect('/index/')
    
    # 使用 session 中的 token 与 storage_url
    headers = {"X-Auth-Token": request.session['token']}
    storage_url = request.session.get('storage_url')
    if not storage_url:
        return HttpResponse("会话中缺少 storage_url，请重新登录。", status=401)

    url4 = f"{storage_url}/{data2}?format=json"
    resp3 = requests.get(url4, headers=headers)

    if resp3.status_code != 200:
        return HttpResponse(f"Swift 对象列表请求失败: {resp3.status_code}\n{resp3.text}", status=resp3.status_code, content_type="text/plain; charset=utf-8")

    try:
        resp4 = resp3.json()
    except ValueError:
        return HttpResponse(f"返回内容非 JSON：\n{resp3.text}", status=502, content_type="text/plain; charset=utf-8")

    # 为每个文件对象添加简短的文件扩展名和类型分类
    for obj in resp4:
        content_type = obj.get('content_type', '')
        filename = obj.get('name', '')
        obj['file_extension'] = get_file_extension(content_type, filename)
        # 添加文件类型分类（用于筛选）
        file_category = get_file_category(content_type, filename)
        obj['file_type_category'] = file_category

    # 获取每页显示条数，默认为10
    per_page = int(request.GET.get('per_page', 10))
    if per_page not in [5, 10, 20, 50]:
        per_page = 10
    
    pages = Paginator(resp4, per_page)
    page_number = request.GET.get('page', 1)
    page = pages.get_page(page_number)
    has_objects = len(resp4) > 0
    
    # 获取用户名（从session中）
    username = request.session.get('user', '用户')
    
    return render(request, 'objects.html', {
        'resp1': page, 
        'data2': data2, 
        'has_objects': has_objects,
        'per_page': per_page,
        'total_items': len(resp4),
        'username': username
    })


def upload(request, data2):
    # 上传文件到指定容器 data2
    if request.method != 'POST':
        return HttpResponse('Invalid method', status=405)

    if 'token' not in request.session:
        return redirect('/index/')

    storage_url = request.session.get('storage_url')
    if not storage_url:
        return HttpResponse('Missing storage_url in session', status=401)

    uploaded = request.FILES.get('myfile')
    if not uploaded:
        return HttpResponse('No file uploaded', status=400)

    # 组装 PUT 到 Swift 的 URL
    filename = uploaded.name
    # Swift API 使用原始文件名（Swift会自动处理URL编码）
    url = f"{storage_url}/{data2}/{filename}"
    headers = {"X-Auth-Token": request.session['token'], 'Content-Type': uploaded.content_type}

    try:
        # requests accepts file-like by passing data=uploaded.read()
        file_data = uploaded.read()
        resp = requests.put(url, headers=headers, data=file_data)
    except Exception as e:
        return HttpResponse(f"Upload failed: {str(e)}", status=502, content_type='text/plain; charset=utf-8')

    if resp.status_code in (201, 202):
        return redirect(f'/objects/{data2}/')
    else:
        return HttpResponse(f"Swift upload failed: {resp.status_code}\n{resp.text}", status=resp.status_code, content_type='text/plain; charset=utf-8')


def delete_object(request, data2, name):
    # 删除对象
    if 'token' not in request.session:
        return redirect('/index/')
    storage_url = request.session.get('storage_url')
    if not storage_url:
        return HttpResponse('Missing storage_url in session', status=401)

    url = f"{storage_url}/{data2}/{name}"
    headers = {"X-Auth-Token": request.session['token']}
    resp = requests.delete(url, headers=headers)
    if resp.status_code in (204, 200):
        return redirect(f'/objects/{data2}/')
    else:
        return HttpResponse(f"Delete object failed: {resp.status_code}\n{resp.text}", status=resp.status_code, content_type='text/plain; charset=utf-8')


def delete_container(request, name):
    # 删除容器（仅当容器为空时成功），模板里使用 /hmz/main5/<name>
    if 'token' not in request.session:
        return redirect('/index/')
    storage_url = request.session.get('storage_url')
    if not storage_url:
        return HttpResponse('Missing storage_url in session', status=401)

    url = f"{storage_url}/{name}"
    headers = {"X-Auth-Token": request.session['token']}
    resp = requests.delete(url, headers=headers)
    if resp.status_code in (204, 200):
        return redirect('/containers/')
    elif resp.status_code == 409:
        # 容器非空
        return HttpResponse('删除失败：容器非空，请先删除容器中的对象。', status=409)
    else:
        return HttpResponse(f"Delete container failed: {resp.status_code}\n{resp.text}", status=resp.status_code, content_type='text/plain; charset=utf-8')


def format_file_size(bytes_size):
    """格式化文件大小"""
    if not bytes_size or bytes_size == 0:
        return '0 B'
    try:
        bytes_size = int(bytes_size)
    except (ValueError, TypeError):
        return '未知'
    
    k = 1024
    sizes = ['B', 'KB', 'MB', 'GB', 'TB']
    i = 0
    while bytes_size >= k and i < len(sizes) - 1:
        bytes_size /= k
        i += 1
    return f"{bytes_size:.2f} {sizes[i]}"


def get_file_extension(content_type, filename):
    """
    根据 Content-Type 和文件名获取简短的文件扩展名
    返回格式：docx, xlsx, pptx, pdf, jpg 等
    """
    # 优先从文件名获取扩展名
    if filename and '.' in filename:
        ext = filename.split('.')[-1].lower()
        # 验证扩展名是否合理（2-5个字符）
        if 2 <= len(ext) <= 5:
            return ext
    
    # 如果文件名没有扩展名，从 Content-Type 推断
    if not content_type:
        return '未知'
    
    content_type_lower = content_type.lower()
    
    # MIME 类型到扩展名的映射
    mime_to_ext = {
        # Office 文档
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
        'application/msword': 'doc',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'xlsx',
        'application/vnd.ms-excel': 'xls',
        'application/vnd.openxmlformats-officedocument.presentationml.presentation': 'pptx',
        'application/vnd.ms-powerpoint': 'ppt',
        # 图片
        'image/jpeg': 'jpg',
        'image/png': 'png',
        'image/gif': 'gif',
        'image/webp': 'webp',
        'image/svg+xml': 'svg',
        'image/bmp': 'bmp',
        # 文档
        'application/pdf': 'pdf',
        'text/plain': 'txt',
        'text/html': 'html',
        'text/css': 'css',
        'text/javascript': 'js',
        'application/json': 'json',
        'application/xml': 'xml',
        'text/xml': 'xml',
        # 视频
        'video/mp4': 'mp4',
        'video/webm': 'webm',
        'video/ogg': 'ogg',
        # 音频
        'audio/mpeg': 'mp3',
        'audio/wav': 'wav',
        'audio/ogg': 'ogg',
        # 代码
        'application/x-python': 'py',
        'text/x-python': 'py',
    }
    
    # 精确匹配
    if content_type_lower in mime_to_ext:
        return mime_to_ext[content_type_lower]
    
    # 模糊匹配（处理带参数的 Content-Type，如 "application/pdf; charset=utf-8"）
    for mime, ext in mime_to_ext.items():
        if content_type_lower.startswith(mime):
            return ext
    
    # Office 文档的特殊处理
    if 'wordprocessingml' in content_type_lower or 'msword' in content_type_lower:
        return 'docx' if 'openxml' in content_type_lower else 'doc'
    elif 'spreadsheetml' in content_type_lower or 'ms-excel' in content_type_lower:
        return 'xlsx' if 'openxml' in content_type_lower else 'xls'
    elif 'presentationml' in content_type_lower or 'ms-powerpoint' in content_type_lower:
        return 'pptx' if 'openxml' in content_type_lower else 'ppt'
    
    # 通用类型匹配
    if content_type_lower.startswith('image/'):
        return content_type_lower.split('/')[1].split(';')[0]
    elif content_type_lower.startswith('video/'):
        return content_type_lower.split('/')[1].split(';')[0]
    elif content_type_lower.startswith('audio/'):
        return content_type_lower.split('/')[1].split(';')[0]
    elif content_type_lower.startswith('text/'):
        return content_type_lower.split('/')[1].split(';')[0]
    
    return '未知'


def get_file_category(content_type, filename):
    """根据 Content-Type 和文件名判断文件类别"""
    if not content_type:
        # 根据文件扩展名判断
        ext = filename.split('.')[-1].lower() if '.' in filename else ''
        ext_map = {
            'jpg': 'image', 'jpeg': 'image', 'png': 'image', 'gif': 'image',
            'webp': 'image', 'svg': 'image', 'bmp': 'image', 'ico': 'image',
            'pdf': 'pdf',
            'mp4': 'video', 'webm': 'video', 'ogg': 'video', 'avi': 'video',
            'mp3': 'audio', 'wav': 'audio', 'ogg': 'audio', 'm4a': 'audio',
            'txt': 'text', 'md': 'text', 'log': 'text',
            'py': 'code', 'js': 'code', 'html': 'code', 'css': 'code',
            'java': 'code', 'cpp': 'code', 'c': 'code', 'json': 'json',
            'xml': 'xml', 'csv': 'text',
            # Office 文档
            'doc': 'office', 'docx': 'office',
            'xls': 'office', 'xlsx': 'office',
            'ppt': 'office', 'pptx': 'office',
        }
        return ext_map.get(ext, 'other')
    
    content_type_lower = content_type.lower()
    
    if content_type_lower.startswith('image/'):
        return 'image'
    # 先检查是否是代码文件（HTML、CSS、JavaScript等）
    elif content_type_lower in ['text/html', 'text/css']:
        return 'code'
    elif content_type_lower.startswith('application/javascript') or content_type_lower.startswith('text/javascript'):
        return 'code'
    elif content_type_lower.startswith('text/'):
        return 'text'
    elif content_type_lower == 'application/pdf':
        return 'pdf'
    elif content_type_lower.startswith('video/'):
        return 'video'
    elif content_type_lower.startswith('audio/'):
        return 'audio'
    elif content_type_lower == 'application/json':
        return 'json'
    elif content_type_lower in ['application/xml', 'text/xml']:
        return 'xml'
    # Office 文档识别
    elif ('wordprocessingml' in content_type_lower or 'msword' in content_type_lower or
          'spreadsheetml' in content_type_lower or 'ms-excel' in content_type_lower or
          'presentationml' in content_type_lower or 'ms-powerpoint' in content_type_lower):
        return 'office'
    else:
        # 根据文件扩展名进一步判断代码文件和Office文件
        ext = filename.split('.')[-1].lower() if '.' in filename else ''
        code_extensions = ['py', 'js', 'html', 'css', 'java', 'cpp', 'c', 'php', 'rb', 'go', 'rs', 'swift', 'kt', 'ts', 'tsx', 'jsx', 'vue', 'scss', 'less', 'sass']
        office_extensions = ['doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx']
        if ext in code_extensions:
            return 'code'
        elif ext in office_extensions:
            return 'office'
        return 'other'


def view_object(request, data2, name):
    """
    查看对象 - 改进版
    先获取文件元数据，然后根据文件类型和大小决定预览方式
    content_type通过查询参数传递，避免path转换器的贪婪匹配问题
    """
    # 检查登录状态
    if 'token' not in request.session:
        return redirect('/index/')
    
    storage_url = request.session.get('storage_url')
    if not storage_url:
        return HttpResponse('会话中缺少 storage_url，请重新登录。', status=401, content_type='text/plain; charset=utf-8')

    # Django的path转换器会自动解码URL参数
    decoded_name = name  # Django已经自动解码了
    # content_type从查询参数获取（避免path转换器的贪婪匹配问题）
    decoded_content_type = request.GET.get('content_type', None)
    
    # 构建Swift API请求URL
    # 与delete_object和download_object保持一致，直接使用原始文件名
    # requests库在发送请求时会自动处理URL编码
    url = f"{storage_url}/{data2}/{decoded_name}"
    
    # 调试日志（生产环境可以移除）
    logger.debug(f"View object - decoded_name: {decoded_name}, url: {url}, content_type: {decoded_content_type}")
    
    headers = {"X-Auth-Token": request.session['token']}
    
    # 步骤1：先发送 HEAD 请求获取文件元数据（不下载文件内容）
    try:
        resp_head = requests.head(url, headers=headers, timeout=10)
    except requests.exceptions.Timeout:
        return HttpResponse('请求超时，请稍后重试。', status=504, content_type='text/plain; charset=utf-8')
    except requests.exceptions.RequestException as e:
        return HttpResponse(f'网络错误：{str(e)}', status=502, content_type='text/plain; charset=utf-8')
    
    # 处理 HEAD 请求响应
    if resp_head.status_code == 404:
        return HttpResponse('文件不存在。', status=404, content_type='text/plain; charset=utf-8')
    elif resp_head.status_code == 403:
        return HttpResponse('没有权限访问此文件。', status=403, content_type='text/plain; charset=utf-8')
    elif resp_head.status_code not in (200, 204):
        return HttpResponse(f'获取文件信息失败: {resp_head.status_code}\n{resp_head.text}', 
                          status=resp_head.status_code, content_type='text/plain; charset=utf-8')
    
    # 提取文件元数据
    file_size = resp_head.headers.get('Content-Length')
    try:
        file_size_int = int(file_size) if file_size else 0
    except (ValueError, TypeError):
        file_size_int = 0
    
    # 获取实际的 Content-Type（可能比URL参数中的更准确）
    actual_content_type = resp_head.headers.get('Content-Type', decoded_content_type)
    if not actual_content_type:
        actual_content_type = decoded_content_type
    
    # 获取修改时间
    last_modified = resp_head.headers.get('Last-Modified', '')
    
    # 获取ETag（用于缓存）
    etag = resp_head.headers.get('ETag', '')
    
    # 判断文件类别（使用解码后的文件名）
    file_category = get_file_category(actual_content_type, decoded_name)
    
    # 判断是否使用详情页（大文件或需要详细查看的文件使用详情页）
    # 小文件（<5MB）且是图片/文本可以使用快速预览，其他都使用详情页
    use_detail_page = True  # 默认使用详情页
    if file_size_int < 5 * 1024 * 1024 and file_category in ['image', 'text']:
        use_detail_page = False
    
    # 如果是快速预览模式（小图片或小文本），直接返回内容
    if not use_detail_page:
        try:
            resp = requests.get(url, headers=headers, timeout=30)
            if resp.status_code == 200:
                if file_category == 'image':
                    return HttpResponse(resp.content, content_type=actual_content_type)
                elif file_category == 'text':
                    # 尝试检测编码
                    try:
                        content = resp.content
                        # 尝试UTF-8
                        try:
                            text_content = content.decode('utf-8')
                        except UnicodeDecodeError:
                            # 尝试GBK
                            try:
                                text_content = content.decode('gbk')
                            except UnicodeDecodeError:
                                # 尝试GB2312
                                try:
                                    text_content = content.decode('gb2312')
                                except UnicodeDecodeError:
                                    # 最后尝试latin-1
                                    text_content = content.decode('latin-1', errors='replace')
                        return HttpResponse(text_content, content_type='text/plain; charset=utf-8')
                    except Exception as e:
                        return HttpResponse(f'文本解码失败：{str(e)}', status=500, content_type='text/plain; charset=utf-8')
        except requests.exceptions.RequestException as e:
            return HttpResponse(f'获取文件内容失败：{str(e)}', status=502, content_type='text/plain; charset=utf-8')
    
    # 详情页模式：获取文件内容并渲染模板
    try:
        resp = requests.get(url, headers=headers, timeout=60)
        if resp.status_code != 200:
            return HttpResponse(f'获取文件失败: {resp.status_code}\n{resp.text}', 
                              status=resp.status_code, content_type='text/plain; charset=utf-8')
        
        file_content = resp.content
        
        # 格式化文件大小
        formatted_size = format_file_size(file_size_int)
        
        # 格式化修改时间
        formatted_time = last_modified
        if last_modified:
            try:
                from email.utils import parsedate_to_datetime
                import datetime
                dt = parsedate_to_datetime(last_modified)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=datetime.timezone.utc)
                formatted_time = dt.astimezone().strftime('%Y-%m-%d %H:%M:%S')
            except Exception:
                pass
        
        # 获取用户名
        username = request.session.get('user', '用户')
        
        # 根据文件类型处理文件内容
        processed_content = None
        if file_category in ['image', 'pdf']:
            # 图片和PDF：转换为base64编码（小文件）
            import base64
            # 对于大文件，限制base64编码（避免内存问题）
            if file_size_int < 10 * 1024 * 1024:  # 小于10MB才转换为base64
                processed_content = base64.b64encode(file_content).decode('utf-8')
            else:
                # 大文件使用流式URL（对于图片和PDF，大文件也使用流式URL）
                processed_content = None
        elif file_category in ['video', 'audio']:
            # 视频和音频：统一使用流式URL（支持Range请求，可以seek）
            # 不使用base64，因为视频/音频文件通常较大，且需要支持流式播放
            processed_content = None
        elif file_category in ['text', 'code', 'json', 'xml']:
            # 文本文件：尝试解码为文本
            try:
                # 尝试UTF-8
                try:
                    processed_content = file_content.decode('utf-8')
                except UnicodeDecodeError:
                    # 尝试GBK
                    try:
                        processed_content = file_content.decode('gbk')
                    except UnicodeDecodeError:
                        # 尝试GB2312
                        try:
                            processed_content = file_content.decode('gb2312')
                        except UnicodeDecodeError:
                            # 最后尝试latin-1（不会失败）
                            processed_content = file_content.decode('latin-1', errors='replace')
            except Exception as e:
                logger.warning(f'文本解码失败: {str(e)}')
                processed_content = file_content.decode('utf-8', errors='replace')
        else:
            # 其他类型：转换为base64（用于下载链接等）
            import base64
            processed_content = base64.b64encode(file_content).decode('utf-8')
        
        # 检测代码语言（用于代码高亮）
        code_language = 'plaintext'
        if file_category == 'code':
            ext = decoded_name.split('.')[-1].lower() if '.' in decoded_name else ''
            lang_map = {
                'py': 'python', 'js': 'javascript', 'html': 'html', 'css': 'css',
                'java': 'java', 'cpp': 'cpp', 'c': 'c', 'php': 'php',
                'rb': 'ruby', 'go': 'go', 'rs': 'rust', 'swift': 'swift',
                'kt': 'kotlin', 'sql': 'sql', 'sh': 'bash', 'bat': 'dos',
                'json': 'json', 'xml': 'xml', 'yaml': 'yaml', 'yml': 'yaml'
            }
            code_language = lang_map.get(ext, 'plaintext')
        elif file_category == 'json':
            code_language = 'json'
        elif file_category == 'xml':
            code_language = 'xml'
        
        # 获取文件扩展名（简短格式）
        file_extension = get_file_extension(actual_content_type, decoded_name)
        
        # 准备上下文数据
        context = {
            'file_name': decoded_name,  # 使用解码后的文件名
            'file_size': file_size_int,
            'formatted_size': formatted_size,
            'content_type': actual_content_type,  # 完整的MIME类型（用于技术显示）
            'file_extension': file_extension.upper() if file_extension != '未知' else file_extension,  # 简短扩展名（用于用户显示）
            'file_category': file_category,
            'code_language': code_language,  # 代码语言（用于高亮）
            'last_modified': formatted_time,
            'container_name': data2,
            'etag': etag,
            'username': username,
            'file_content': processed_content,  # 处理后的内容（base64或文本）
        }
        
        return render(request, 'object_detail.html', context)
        
    except requests.exceptions.Timeout:
        return HttpResponse('文件下载超时，文件可能过大，请尝试下载查看。', 
                         status=504, content_type='text/plain; charset=utf-8')
    except requests.exceptions.RequestException as e:
        return HttpResponse(f'获取文件内容失败：{str(e)}', status=502, content_type='text/plain; charset=utf-8')
    except Exception as e:
        logger.exception('Unexpected error in view_object')
        return HttpResponse(f'处理文件时发生错误：{str(e)}', status=500, content_type='text/plain; charset=utf-8')


def download_object(request, data2, name):
    # 下载对象
    if 'token' not in request.session:
        return redirect('/index/')
    storage_url = request.session.get('storage_url')
    if not storage_url:
        return HttpResponse('Missing storage_url in session', status=401)

    url = f"{storage_url}/{data2}/{name}"
    headers = {"X-Auth-Token": request.session['token']}
    resp = requests.get(url, headers=headers)

    if resp.status_code == 200:
        response = HttpResponse(resp.content, content_type='application/octet-stream')
        response['Content-Disposition'] = f'attachment; filename="{name}"'
        return response
    else:
        return HttpResponse(f"下载对象失败: {resp.status_code}\n{resp.text}", status=resp.status_code, content_type='text/plain; charset=utf-8')


def stream_media(request, data2, name):
    """
    流式传输媒体文件（视频/音频）
    用于视频和音频预览，支持范围请求（Range requests）以便视频可以seek
    """
    if 'token' not in request.session:
        return HttpResponse('未登录', status=401)
    
    storage_url = request.session.get('storage_url')
    if not storage_url:
        return HttpResponse('会话中缺少 storage_url', status=401)
    
    # 构建Swift API请求URL
    decoded_name = name  # Django已经自动解码了
    url = f"{storage_url}/{data2}/{decoded_name}"
    headers = {"X-Auth-Token": request.session['token']}
    
    # 获取Content-Type（用于确定文件类型）
    content_type = request.GET.get('content_type', '')
    
    # 支持HTTP Range请求（用于视频seek）
    range_header = request.META.get('HTTP_RANGE', '').strip()
    if range_header:
        # 解析Range头
        range_match = range_header.replace('bytes=', '').split('-')
        start = int(range_match[0]) if range_match[0] else None
        end = int(range_match[1]) if len(range_match) > 1 and range_match[1] else None
        
        # 添加Range头到Swift请求
        if start is not None:
            if end is not None:
                headers['Range'] = f'bytes={start}-{end}'
            else:
                headers['Range'] = f'bytes={start}-'
    
    try:
        # 流式传输文件
        resp = requests.get(url, headers=headers, stream=True, timeout=60)
        
        if resp.status_code == 206:  # Partial Content (Range请求)
            response = StreamingHttpResponse(resp.iter_content(chunk_size=8192), content_type=resp.headers.get('Content-Type', content_type))
            response['Content-Range'] = resp.headers.get('Content-Range', '')
            response['Accept-Ranges'] = 'bytes'
            response['Content-Length'] = resp.headers.get('Content-Length', '')
            response.status_code = 206
            return response
        elif resp.status_code == 200:
            # 完整文件
            response = StreamingHttpResponse(resp.iter_content(chunk_size=8192), content_type=resp.headers.get('Content-Type', content_type))
            response['Accept-Ranges'] = 'bytes'
            response['Content-Length'] = resp.headers.get('Content-Length', '')
            return response
        else:
            return HttpResponse(f"获取文件失败: {resp.status_code}\n{resp.text}", 
                              status=resp.status_code, content_type='text/plain; charset=utf-8')
    except requests.exceptions.RequestException as e:
        return HttpResponse(f'获取文件失败：{str(e)}', status=502, content_type='text/plain; charset=utf-8')


def preview_object_ajax(request, data2, name):
    """
    AJAX预览文件 - 返回JSON格式的文件内容
    用于模态框快速预览
    """
    if 'token' not in request.session:
        return JsonResponse({'success': False, 'error': '未登录'}, status=401)
    
    storage_url = request.session.get('storage_url')
    if not storage_url:
        return JsonResponse({'success': False, 'error': '会话中缺少 storage_url'}, status=401)
    
    # 获取content_type
    content_type = request.GET.get('content_type', '')
    
    # 构建Swift API请求URL
    decoded_name = name  # Django已经自动解码了
    url = f"{storage_url}/{data2}/{decoded_name}"
    headers = {"X-Auth-Token": request.session['token']}
    
    try:
        # 先发送HEAD请求获取文件信息
        resp_head = requests.head(url, headers=headers, timeout=10)
        if resp_head.status_code not in (200, 204):
            return JsonResponse({
                'success': False, 
                'error': f'获取文件信息失败: {resp_head.status_code}'
            }, status=resp_head.status_code)
        
        # 获取文件大小
        file_size = resp_head.headers.get('Content-Length')
        try:
            file_size_int = int(file_size) if file_size else 0
        except (ValueError, TypeError):
            file_size_int = 0
        
        # 获取实际的Content-Type
        actual_content_type = resp_head.headers.get('Content-Type', content_type)
        if not actual_content_type:
            actual_content_type = content_type
        
        # 判断文件类别
        file_category = get_file_category(actual_content_type, decoded_name)
        
        # 获取文件内容
        resp = requests.get(url, headers=headers, timeout=30)
        if resp.status_code != 200:
            return JsonResponse({
                'success': False,
                'error': f'获取文件内容失败: {resp.status_code}'
            }, status=resp.status_code)
        
        file_content = resp.content
        
        # 根据文件类型处理内容
        import base64
        if file_category == 'image':
            # 图片：转换为base64
            content_base64 = base64.b64encode(file_content).decode('utf-8')
            return JsonResponse({
                'success': True,
                'file_name': decoded_name,
                'file_size': file_size_int,
                'content_type': actual_content_type,
                'file_category': file_category,
                'content': content_base64,
                'content_format': 'base64'
            })
        elif file_category == 'text':
            # 文本：尝试解码
            try:
                try:
                    text_content = file_content.decode('utf-8')
                except UnicodeDecodeError:
                    try:
                        text_content = file_content.decode('gbk')
                    except UnicodeDecodeError:
                        try:
                            text_content = file_content.decode('gb2312')
                        except UnicodeDecodeError:
                            text_content = file_content.decode('latin-1', errors='replace')
                return JsonResponse({
                    'success': True,
                    'file_name': decoded_name,
                    'file_size': file_size_int,
                    'content_type': actual_content_type,
                    'file_category': file_category,
                    'content': text_content,
                    'content_format': 'text'
                })
            except Exception as e:
                return JsonResponse({
                    'success': False,
                    'error': f'文本解码失败: {str(e)}'
                }, status=500)
        else:
            # 其他类型不支持快速预览
            return JsonResponse({
                'success': False,
                'error': '此文件类型不支持快速预览，请使用详情页查看'
            }, status=400)
            
    except requests.exceptions.Timeout:
        return JsonResponse({
            'success': False,
            'error': '请求超时，请稍后重试'
        }, status=504)
    except requests.exceptions.RequestException as e:
        return JsonResponse({
            'success': False,
            'error': f'网络错误: {str(e)}'
        }, status=502)
    except Exception as e:
        logger.exception('Unexpected error in preview_object_ajax')
        return JsonResponse({
            'success': False,
            'error': f'处理文件时发生错误: {str(e)}'
        }, status=500)

# 创建容器
def create_container(request):
    if request.method == 'POST':
        # 检查是否已登录且有 token
        if 'token' not in request.session:
            return JsonResponse({'success': False, 'message': '未登录'})
        
        container_name = request.POST.get('container_name')
        if not container_name:
            return JsonResponse({'success': False, 'message': '容器名不能为空'})
            
        headers = {"X-Auth-Token": request.session['token']}
        storage_url = request.session.get('storage_url')
        if not storage_url:
            return JsonResponse({'success': False, 'message': '会话中缺少 storage_url，请重新登录。'})

        # 发送PUT请求创建容器，并写入容器 metadata 保存创建时间（ISO UTC）
        import datetime
        created_iso = datetime.datetime.utcnow().replace(microsecond=0).isoformat() + 'Z'
        headers_with_meta = headers.copy()
        # Swift 支持以 X-Container-Meta-<name> 设置容器元数据
        headers_with_meta['X-Container-Meta-Created-At'] = created_iso
        url = f"{storage_url}/{container_name}"
        try:
            logger.info('Attempting to create container %s at %s', container_name, url)
            response = requests.put(url, headers=headers_with_meta)
            logger.info('Swift create response for %s: %s %s', container_name, response.status_code, response.text)
        except Exception as e:
            logger.exception('Exception while creating container %s: %s', container_name, str(e))
            return JsonResponse({'success': False, 'message': f'创建容器时发生异常: {str(e)}'})

        if response.status_code in [201, 202]:
            # 返回创建的容器名与创建时间，前端可据此高亮并显示通知
            return JsonResponse({
                'success': True,
                'message': f'容器 "{container_name}" 创建成功',
                'container': container_name,
                'created_at': created_iso
            })
        else:
            return JsonResponse({'success': False, 'message': f'创建容器失败: {response.status_code} {response.text}'})

    return JsonResponse({'success': False, 'message': '无效请求方法'})
