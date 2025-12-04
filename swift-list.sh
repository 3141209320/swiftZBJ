#!/bin/bash
# Swift 容器文件查看脚本
# 使用方法: ./swift-list.sh [容器名]
# 如果不提供容器名，则列出所有容器

# ========== 配置区域 ==========
# 请修改以下配置为你的实际值
AUTH_URL="http://192.168.25.225:5000/v3/auth/tokens"
USERNAME="你的用户名"
PASSWORD="你的密码"
PROJECT_NAME="admin"
# =============================

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# 检查依赖
if ! command -v python3 &> /dev/null; then
    echo -e "${RED}错误: 未找到 python3，请先安装 Python 3${NC}"
    exit 1
fi

# 获取 token
echo -e "${YELLOW}正在获取认证 Token...${NC}"
TOKEN_RESPONSE=$(curl -s -i -X POST "$AUTH_URL" \
  -H "Content-Type: application/json" \
  -d "{
    \"auth\": {
      \"identity\": {
        \"methods\": [\"password\"],
        \"password\": {
          \"user\": {
            \"domain\": {\"name\": \"default\"},
            \"name\": \"$USERNAME\",
            \"password\": \"$PASSWORD\"
          }
        }
      },
      \"scope\": {
        \"project\": {
          \"domain\": {\"name\": \"default\"},
          \"name\": \"$PROJECT_NAME\"
        }
      }
    }
  }")

if [ $? -ne 0 ]; then
    echo -e "${RED}错误: 无法连接到 OpenStack 服务${NC}"
    exit 1
fi

TOKEN=$(echo "$TOKEN_RESPONSE" | grep -i "X-Subject-Token" | awk '{print $2}' | tr -d '\r')

if [ -z "$TOKEN" ]; then
    echo -e "${RED}错误: 认证失败，请检查用户名和密码${NC}"
    exit 1
fi

echo -e "${GREEN}✓ Token 获取成功${NC}"

# 获取 storage_url
RESPONSE=$(curl -s -X POST "$AUTH_URL" \
  -H "Content-Type: application/json" \
  -d "{
    \"auth\": {
      \"identity\": {
        \"methods\": [\"password\"],
        \"password\": {
          \"user\": {
            \"domain\": {\"name\": \"default\"},
            \"name\": \"$USERNAME\",
            \"password\": \"$PASSWORD\"
          }
        }
      },
      \"scope\": {
        \"project\": {
          \"domain\": {\"name\": \"default\"},
          \"name\": \"$PROJECT_NAME\"
        }
      }
    }
  }")

STORAGE_URL=$(echo "$RESPONSE" | python3 -c "
import sys, json
try:
    data = json.load(sys.stdin)
    for svc in data.get('token', {}).get('catalog', []):
        if svc.get('type') == 'object-store':
            endpoints = svc.get('endpoints', [])
            public = next((e for e in endpoints if e.get('interface') == 'public'), None)
            if public:
                url = public.get('url', '').replace('controller', '192.168.25.225')
                print(url)
                break
except Exception as e:
    sys.exit(1)
" 2>/dev/null)

if [ -z "$STORAGE_URL" ]; then
    echo -e "${RED}错误: 无法获取 Storage URL${NC}"
    exit 1
fi

echo -e "${GREEN}✓ Storage URL 获取成功${NC}"
echo ""

# 根据参数决定显示内容
if [ -z "$1" ]; then
    # 列出所有容器
    echo -e "${YELLOW}=== Swift 容器列表 ===${NC}"
    CONTAINERS=$(curl -s -X GET "${STORAGE_URL}?format=json" \
      -H "X-Auth-Token: $TOKEN")
    
    if [ $? -ne 0 ]; then
        echo -e "${RED}错误: 无法获取容器列表${NC}"
        exit 1
    fi
    
    echo "$CONTAINERS" | python3 -c "
import sys, json
try:
    containers = json.load(sys.stdin)
    if isinstance(containers, list) and len(containers) > 0:
        print(f\"{'容器名':<40} {'操作'}\")
        print('-' * 60)
        for container in containers:
            name = container if isinstance(container, str) else container.get('name', '')
            print(f\"{name:<40} 使用: ./swift-list.sh {name}\")
    else:
        print('暂无容器')
except Exception as e:
    print('解析错误:', e)
    sys.exit(1)
"
else
    # 列出指定容器的文件
    CONTAINER_NAME="$1"
    echo -e "${YELLOW}=== 容器 '$CONTAINER_NAME' 中的文件 ===${NC}"
    
    FILES=$(curl -s -X GET "${STORAGE_URL}/${CONTAINER_NAME}?format=json" \
      -H "X-Auth-Token: $TOKEN")
    
    if [ $? -ne 0 ]; then
        echo -e "${RED}错误: 无法获取文件列表${NC}"
        exit 1
    fi
    
    # 检查是否是错误响应
    if echo "$FILES" | grep -q "error\|Error\|ERROR"; then
        echo -e "${RED}$FILES${NC}"
        exit 1
    fi
    
    echo "$FILES" | python3 -c "
import sys, json

def format_size(size):
    \"\"\"格式化文件大小\"\"\"
    if size < 1024:
        return f'{size} B'
    elif size < 1024*1024:
        return f'{size/1024:.2f} KB'
    elif size < 1024*1024*1024:
        return f'{size/(1024*1024):.2f} MB'
    else:
        return f'{size/(1024*1024*1024):.2f} GB'

try:
    files = json.load(sys.stdin)
    if isinstance(files, list) and len(files) > 0:
        print(f\"{'文件名':<50} {'大小':>15} {'修改时间':>25}\")
        print('-' * 90)
        total_size = 0
        for item in files:
            name = item.get('name', '')
            size = item.get('bytes', 0)
            modified = item.get('last_modified', '')
            total_size += size
            size_str = format_size(size)
            print(f\"{name:<50} {size_str:>15} {modified:>25}\")
        print('-' * 90)
        print(f\"总计: {len(files)} 个文件, {format_size(total_size)}\")
    else:
        print('容器为空，暂无文件')
except json.JSONDecodeError as e:
    print('JSON 解析错误:', e)
    print('原始响应:', sys.stdin.read())
    sys.exit(1)
except Exception as e:
    print('错误:', e)
    sys.exit(1)
"
fi

