# Django 项目运行说明

## 快速启动（推荐）

**方法一：使用启动脚本（最简单）**
1. 双击 `run.bat` 文件
2. 等待服务器启动
3. 浏览器访问：http://127.0.0.1:8000

## 手动启动步骤

**方法二：命令行启动**

1. **打开命令行（CMD 或 PowerShell）**

2. **进入项目目录**
   ```bash
   cd E:\swiftZBJ2023402030618\swiftZBJ
   ```

3. **激活虚拟环境**
   ```bash
   venv\Scripts\activate
   ```
   激活成功后，命令行前面会显示 `(venv)`

4. **启动 Django 服务器**
   ```bash
   py manage.py runserver
   ```

5. **访问项目**
   浏览器打开：http://127.0.0.1:8000

6. **停止服务器**
   按 `Ctrl + C`

## 重要提示

⚠️ **每次运行项目前，必须先激活虚拟环境！**

- ✅ **正确**：激活虚拟环境后运行（命令行前有 `(venv)` 标识）
- ❌ **错误**：直接运行 `python manage.py runserver`（没有激活虚拟环境）

## 安装新依赖

如果 `requirements.txt` 更新了，需要安装新依赖：

```bash
# 1. 激活虚拟环境
venv\Scripts\activate

# 2. 安装依赖
pip install -r requirements.txt
```

## 常见问题

**Q: 提示 "ModuleNotFoundError: No module named 'xxx'"**
A: 说明没有激活虚拟环境，或者依赖没有安装。先激活虚拟环境，然后运行 `pip install -r requirements.txt`

**Q: 如何退出虚拟环境？**
A: 输入 `deactivate` 命令

**Q: 如何查看已安装的包？**
A: 激活虚拟环境后，运行 `pip list`

