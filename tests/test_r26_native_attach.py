from unittest import TestCase
from lib import gaming_native_attach as attach, gaming_mixed as mixed

class AttachTests(TestCase):
    def setUp(self):
        self.source = "masqelec-cloud-projection-test"
        self.root = "/run/projection-test"
        self.lane = "/run/masqelec-native-" + "a"*16
        self.host = f"42 1 0:57 / {self.root} ro,nosuid,nodev,noexec - fuse {self.source} ro"
        self.game = "\n".join(f"{i} 1 0:57 /{name} {self.lane}/{name} ro,nosuid,nodev,noexec - fuse {self.source} ro"
                              for i,name in ((43,"gamedata"),(44,"embedded")))
    def check(self, raw):
        return attach.bindings(self.host,raw,{"root":self.root,"mount_id":42},self.source)
    def test_exact_binds_only(self):
        self.assertEqual(self.check(self.game),self.lane)
    def test_cross_lane_alias_rw_wrong_device_overmount(self):
        for bad in (self.game.replace(self.lane+"/embedded","/run/masqelec-native-"+"b"*16+"/embedded"),
                    self.game+"\n"+self.host,
                    self.game.replace("ro,nosuid","rw,nosuid"),
                    self.game.replace("0:57","0:99"),
                    self.game.replace("/embedded ","/gamedata ",1),
                    self.game+"\n45 1 0:59 / "+self.lane+"/embedded ro - tmpfs none ro",
                    self.game+"\n45 1 0:59 / "+self.lane+"/embedded/child ro - tmpfs none ro"):
            with self.assertRaises(mixed.Denied): self.check(bad)
