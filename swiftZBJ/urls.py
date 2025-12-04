"""swiftXYH URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path
from django.shortcuts import redirect
from app01 import views

urlpatterns = [
    path('', lambda request: redirect('index/')),  # 根路径重定向到index
    path('index/', views.index),  # 显示登录界面
    path('login/', views.login),  # 触发登录功能
    path('containers/', views.containers),  # 显示容器界面
    path('objects/<data2>/', views.objects),  # 显示对象界面
    path('create_container/', views.create_container),  # 创建容器
    path('upload/<data2>/', views.upload),  # 上传对象
    path('main3/<data2>/<path:name>/', views.view_object),  # 查看对象（使用path匹配包含特殊字符的文件名，content_type通过查询参数传递）
    path('preview_ajax/<data2>/<path:name>/', views.preview_object_ajax),  # AJAX预览文件（用于模态框）
    path('stream/<data2>/<path:name>/', views.stream_media),  # 流式传输媒体文件（视频/音频预览）
    path('main4/<data2>/<name>/', views.delete_object),  # 删除对象
    path('download/<data2>/<name>/', views.download_object),  # 下载对象
    path('hmz/main5/<name>/', views.delete_container),  # 删除容器（模板使用此路径）
]