import sys
sys.path.insert(0, r'G:\msm8974\tools\upgrade612')
import dev

script = """d=/sys/kernel/debug/spmi/spmi-0
cat /sys/kernel/debug/spmi/help 2>&1
ls $d
for f in address count mapping data data_raw; do
  echo -n "$f: "
  cat $d/$f 2>&1
done
echo 0x7000 > $d/address
echo 32 > $d/count
echo -n "addr 0x7000 data: "
cat $d/data 2>&1
"""
print(dev.push_root_script(script))
