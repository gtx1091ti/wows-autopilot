import unittest
from unittest.mock import patch
from tools import launch_vm_client as client


class LauncherTest(unittest.TestCase):
    def test_recorded_wgc_labels_ignore_install(self):
        labels=[('asia',.902,1480,44),('warships',.9672,174,240),('开始',.7638,150,374),
                ('您正在运行最新的游戏版本',.9368,160,420),('安装',.999,90,484)]
        self.assertEqual(client.start_point(labels,1536,864),(150,374))
        for i in range(4):
            self.assertIsNone(client.start_point(labels[:i]+labels[i+1:],1536,864))
        self.assertIsNone(client.start_point(labels+[('play',.95,170,390)],1536,864))

    def test_running_client_does_not_open_launcher(self):
        with patch.object(client,'idle'),patch.object(client,'running',return_value=True),patch.object(client.subprocess,'Popen') as start:
            client.run()
            start.assert_not_called()

