import sys
sys.path.insert(0, r'G:\msm8974\tools\upgrade612')
import dev

script = """d=/sys/kernel/debug/spmi/spmi-0
echo 0x0800 > $d/address
echo 32 > $d/count
echo "PON 0x0800:"
cat $d/data
echo 0x1700 > $d/address
echo 32 > $d/count
echo "0x1700:"
cat $d/data
/data/local/tmp/dumpmem_lq 0xfc4cf000 256 /data/local/tmp/spmi_core.bin 2>&1 || /data/local/tmp/dumpmem_lq 2>&1
/data/local/tmp/dumpmem_lq 0xfc4ca000 256 /data/local/tmp/spmi_cnfg.bin 2>&1
ls -l /data/local/tmp/spmi_*.bin
"""
print(dev.push_root_script(script))
import subprocess
r = subprocess.run([dev.ADB, 'pull', '/data/local/tmp/spmi_core.bin', r'G:\msm8974\tools\upgrade612\spmi_core.bin'], capture_output=True, text=True)
print('pull core:', r.stdout, r.stderr)
r = subprocess.run([dev.ADB, 'pull', '/data/local/tmp/spmi_cnfg.bin', r'G:\msm8974\tools\upgrade612\spmi_cnfg.bin'], capture_output=True, text=True)
print('pull cnfg:', r.stdout, r.stderr)
