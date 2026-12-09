# 视频处理服务（视频入库的存储模块）
# 作用：把用户上传的视频「存到本地」，返回保存路径。
# 视频本身不做内容抽取（不抽帧、不转写），入库时用管理员填写的描述文字做向量化，
# 问答命中时按元数据里的 video_path 把视频播放出来。
import os
from datetime import datetime

# 导入项目配置文件（视频保存目录）
import config_data as config


class VideoProcessor(object):
    """
    视频处理服务类
    封装：视频落盘
    """

    @staticmethod
    def save_video(video_bytes: bytes, filename: str) -> str:
        """
        将视频字节保存到本地目录，返回绝对路径
        :param video_bytes: 视频二进制内容
        :param filename: 原始文件名（用于提取扩展名）
        :return: 保存后的视频绝对路径
        """
        # 确保视频目录存在（不存在则自动创建）
        os.makedirs(config.video_dir, exist_ok=True)

        # 提取原始文件扩展名（如 .mp4 / .avi），统一转小写，缺失时默认 .mp4
        ext = os.path.splitext(filename)[1].lower() or ".mp4"

        # 用时间戳生成唯一文件名，避免重名覆盖（微秒级精度保证不重复）
        unique_name = datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ext
        abs_path = os.path.join(config.video_dir, unique_name)

        # 以二进制写模式落盘
        with open(abs_path, "wb") as f:
            f.write(video_bytes)

        return abs_path


if __name__ == '__main__':
    # 程序入口：本地测试视频保存流程
    processor = VideoProcessor()
    # 替换为本地测试视频路径
    test_video = "test.mp4"
    if os.path.exists(test_video):
        with open(test_video, "rb") as f:
            data = f.read()
        result_path = processor.save_video(data, test_video)
        print(f"视频保存路径：{result_path}")
    else:
        print(f"测试视频不存在：{test_video}")