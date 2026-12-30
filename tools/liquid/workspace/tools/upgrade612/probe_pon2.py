import sys
sys.path.insert(0, r'G:\msm8974\tools\upgrade612')
import dev

script = """d=/sys/kernel/debug/spmi/spmi-0
echo 0x0850 > $d/address
echo 64 > $d/count
cat $d/data
"""
print(dev.push_root_script(script))
