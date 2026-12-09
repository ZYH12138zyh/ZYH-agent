# 重建知识库脚本：清空旧库，按 college 标签重新导入 data/ 目录文档
import os
import config_data as config
import permission
from knowledge_base import KnowledgeBaseService, embedding_function


def reset_kb():
    """清空旧向量库与 MD5 去重记录（旧数据没有 college 字段，无法做权限过滤）"""
    from langchain_chroma import Chroma
    store = Chroma(
        collection_name=config.collection_name,
        embedding_function=embedding_function,
        persist_directory=config.persist_directory,
    )
    # 删除整个 collection（清空旧数据）
    store.delete_collection()
    # 清空 MD5 去重记录，避免旧记录拦截重新导入
    open(config.md5_path, 'w', encoding='utf-8').close()
    print("[重建]已清空旧向量库与 MD5 记录")


if __name__ == '__main__':
    reset_kb()
    service = KnowledgeBaseService()

    # 遍历 data/ 目录下所有 txt，按 DOC_COLLEGE_MAP 打标签（未配置的默认 public）
    data_dir = os.path.join(os.path.dirname(__file__), "data")
    for filename in sorted(os.listdir(data_dir)):
        if not filename.endswith(".txt"):
            continue
        college = permission.DOC_COLLEGE_MAP.get(filename, permission.PUBLIC_COLLEGE)
        with open(os.path.join(data_dir, filename), "r", encoding="utf-8") as f:
            content = f.read()
        result = service.upload_by_str(content, filename, college=college)
        print(f"{filename}  college=[{college}]  {result}")
