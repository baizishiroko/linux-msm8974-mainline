#!/usr/bin/env python3
"""Port the reference ashmem driver to the LIQUID Linux 6.12 tree."""

from pathlib import Path


REF = Path("/root/lq-work/ashmem-ref")
KERNEL = Path("/root/liquid-mainline/linux")
ANDROID = KERNEL / "drivers/android"


def replace_once(text: str, old: str, new: str) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"expected one match, got {count}: {old[:80]!r}")
    return text.replace(old, new, 1)


def port_driver() -> None:
    text = (REF / "ashmem.c").read_text()
    replacements = [
        (
            "#include <linux/shmem_fs.h>\n",
            "#include <linux/shmem_fs.h>\n#include <linux/shrinker.h>\n#include <linux/slab.h>\n",
        ),
        ("\tret = __vfs_read(asma->file, buf, len, pos);",
         "\tret = vfs_read(asma->file, buf, len, pos);"),
        (
            """static int ashmem_vmfile_mmap(struct file *file, struct vm_area_struct *vma)
{
\t/* do not allow to mmap ashmem backing shmem file directly */
\treturn -EPERM;
}

static unsigned long
ashmem_vmfile_get_unmapped_area(struct file *file, unsigned long addr,
\t\t\t\tunsigned long len, unsigned long pgoff,
\t\t\t\tunsigned long flags)
{
\treturn current->mm->get_unmapped_area(file, addr, len, pgoff, flags);
}

""",
            "",
        ),
        (
            "\tstatic struct file_operations vmfile_fops;\n",
            "",
        ),
        (
            "\tif (unlikely((vma->vm_flags & ~calc_vm_prot_bits(asma->prot_mask)) &\n"
            "\t\t     calc_vm_prot_bits(PROT_MASK))) {",
            "\tif (unlikely((vma->vm_flags & ~calc_vm_prot_bits(asma->prot_mask, 0)) &\n"
            "\t\t     calc_vm_prot_bits(PROT_MASK, 0))) {",
        ),
        (
            "\tvma->vm_flags &= ~calc_vm_may_flags(~asma->prot_mask);",
            "\tvm_flags_clear(vma, calc_vm_may_flags(~asma->prot_mask));",
        ),
        (
            """\t\t/*
\t\t * override mmap operation of the vmfile so that it can't be
\t\t * remapped which would lead to creation of a new vma with no
\t\t * asma permission checks. Have to override get_unmapped_area
\t\t * as well to prevent VM_BUG_ON check for f_ops modification.
\t\t */
\t\tif (!vmfile_fops.mmap) {
\t\t\tvmfile_fops = *vmfile->f_op;
\t\t\tvmfile_fops.mmap = ashmem_vmfile_mmap;
\t\t\tvmfile_fops.get_unmapped_area =
\t\t\t\t\tashmem_vmfile_get_unmapped_area;
\t\t}
\t\tvmfile->f_op = &vmfile_fops;
\t}
\tget_file(asma->file);

\tif (vma->vm_flags & VM_SHARED)
\t\tshmem_set_file(vma, asma->file);
\telse {
\t\tif (vma->vm_file)
\t\t\tfput(vma->vm_file);
\t\tvma->vm_file = asma->file;
\t}
""",
            """\t}
\tvma_set_file(vma, asma->file);
\tret = call_mmap(asma->file, vma);
""",
        ),
        (
            """\tif (!mutex_trylock(&ashmem_mutex))
\t\treturn -1;

\tlist_for_each_entry_safe(range, next, &ashmem_lru_list, lru) {""",
            """\tif (!mutex_trylock(&ashmem_mutex))
\t\treturn SHRINK_STOP;

\tif (!sc->nr_to_scan) {
\t\tmutex_unlock(&ashmem_mutex);
\t\treturn 0;
\t}

\tlist_for_each_entry_safe(range, next, &ashmem_lru_list, lru) {""",
        ),
        (
            "\t\tif (--sc->nr_to_scan <= 0)\n\t\t\tbreak;",
            "\t\tif (--sc->nr_to_scan == 0)\n\t\t\tbreak;",
        ),
        (
            """static struct shrinker ashmem_shrinker = {
\t.count_objects = ashmem_shrink_count,
\t.scan_objects = ashmem_shrink_scan,
\t/*
\t * XXX (dchinner): I wish people would comment on why they need on
\t * significant changes to the default value here
\t */
\t.seeks = DEFAULT_SEEKS * 4,
};""",
            "static struct shrinker *ashmem_shrinker;",
        ),
        (
            """\t\t\tret = ashmem_shrink_count(&ashmem_shrinker, &sc);
\t\t\tashmem_shrink_scan(&ashmem_shrinker, &sc);""",
            """\t\t\tret = ashmem_shrink_count(ashmem_shrinker, &sc);
\t\t\tashmem_shrink_scan(ashmem_shrinker, &sc);""",
        ),
        (
            """\t.name = "ashmem",
\t.fops = &ashmem_fops,
};""",
            """\t.name = "ashmem",
\t.fops = &ashmem_fops,
\t.mode = 0666,
};""",
        ),
        (
            """static int __init ashmem_init(void)
{
\tint ret;

\tashmem_area_cachep = kmem_cache_create("ashmem_area_cache",
\t\t\t\t\t       sizeof(struct ashmem_area),
\t\t\t\t\t       0, 0, NULL);
\tif (unlikely(!ashmem_area_cachep)) {
\t\tpr_err("failed to create slab cache\\n");
\t\treturn -ENOMEM;
\t}

\tashmem_range_cachep = kmem_cache_create("ashmem_range_cache",
\t\t\t\t\t\tsizeof(struct ashmem_range),
\t\t\t\t\t\t0, 0, NULL);
\tif (unlikely(!ashmem_range_cachep)) {
\t\tpr_err("failed to create slab cache\\n");
\t\treturn -ENOMEM;
\t}

\tret = misc_register(&ashmem_misc);
\tif (unlikely(ret)) {
\t\tpr_err("failed to register misc device!\\n");
\t\treturn ret;
\t}

\tregister_shrinker(&ashmem_shrinker);

\tpr_info("initialized\\n");

\treturn 0;
}""",
            """static int __init ashmem_init(void)
{
\tint ret;

\tashmem_area_cachep = kmem_cache_create("ashmem_area_cache",
\t\t\t\t\t       sizeof(struct ashmem_area),
\t\t\t\t\t       0, 0, NULL);
\tif (unlikely(!ashmem_area_cachep)) {
\t\tpr_err("failed to create area slab cache\\n");
\t\treturn -ENOMEM;
\t}

\tashmem_range_cachep = kmem_cache_create("ashmem_range_cache",
\t\t\t\t\t\tsizeof(struct ashmem_range),
\t\t\t\t\t\t0, 0, NULL);
\tif (unlikely(!ashmem_range_cachep)) {
\t\tpr_err("failed to create range slab cache\\n");
\t\tret = -ENOMEM;
\t\tgoto err_area_cache;
\t}

\tret = misc_register(&ashmem_misc);
\tif (unlikely(ret)) {
\t\tpr_err("failed to register misc device!\\n");
\t\tgoto err_range_cache;
\t}

\tashmem_shrinker = shrinker_alloc(SHRINKER_NONSLAB, "ashmem");
\tif (unlikely(!ashmem_shrinker)) {
\t\tpr_err("failed to allocate shrinker\\n");
\t\tret = -ENOMEM;
\t\tgoto err_misc;
\t}
\tashmem_shrinker->count_objects = ashmem_shrink_count;
\tashmem_shrinker->scan_objects = ashmem_shrink_scan;
\tashmem_shrinker->seeks = DEFAULT_SEEKS * 4;
\tshrinker_register(ashmem_shrinker);

\tpr_info("initialized\\n");

\treturn 0;

err_misc:
\tmisc_deregister(&ashmem_misc);
err_range_cache:
\tkmem_cache_destroy(ashmem_range_cachep);
err_area_cache:
\tkmem_cache_destroy(ashmem_area_cachep);
\treturn ret;
}""",
        ),
    ]
    for old, new in replacements:
        text = replace_once(text, old, new)
    (ANDROID / "ashmem.c").write_text(text)

    header = (REF / "ashmem_driver.h").read_text()
    header = replace_once(header, '#include "uapi/ashmem.h"', '#include "ashmem_uapi.h"')
    (ANDROID / "ashmem.h").write_text(header)
    (ANDROID / "ashmem_uapi.h").write_text((REF / "ashmem_uapi.h").read_text())


def port_build_files() -> None:
    kconfig = ANDROID / "Kconfig"
    text = kconfig.read_text()
    marker = 'menu "Android"\n\n'
    block = """config ASHMEM
\tbool "Android Anonymous Shared Memory (ashmem)"
\tdepends on MMU && SHMEM
\tdefault n
\thelp
\t  Anonymous shared memory device used by Android userspace.

"""
    if "config ASHMEM\n" not in text:
        text = replace_once(text, marker, marker + block)
        kconfig.write_text(text)

    makefile = ANDROID / "Makefile"
    text = makefile.read_text()
    line = "obj-$(CONFIG_ASHMEM)\t\t+= ashmem.o\n"
    if line not in text:
        makefile.write_text(text + line)

    defconfig = KERNEL / "arch/arm/configs/liquid_bringup_defconfig"
    text = defconfig.read_text()
    if "CONFIG_ASHMEM=y\n" not in text:
        defconfig.write_text(
            replace_once(
                text,
                "CONFIG_ANDROID_BINDER_IPC=y\n",
                "CONFIG_ASHMEM=y\nCONFIG_ANDROID_BINDER_IPC=y\n",
            )
        )


if __name__ == "__main__":
    port_driver()
    port_build_files()
    print("ASHMEM_612_PORT_DONE")
