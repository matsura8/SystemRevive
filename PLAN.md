# SystemRevive: Project Plan

**An offline, AI-assisted USB recovery disk that diagnoses and repairs Windows and Linux boot failures and finds hardware faults.**

Status: Planning draft v0.1 (2026-12-20)
License target: GPL-3.0-or-later (project code), open-weight model under Apache-2.0 or MIT
Distribution: a hybrid ISO image (written to USB or burned to DVD) with signed checksums

---

## 1. Goals and non-goals

### Goals

1. **Boot almost any x86-64 PC from USB**, with Secure Boot on or off and UEFI or legacy BIOS, and with no network.
2. **Find out why the installed OS doesn't fully boot**: Windows 10/11 (and Server 2016+), plus the major Linux families (Debian/Ubuntu, Fedora/RHEL, Arch, openSUSE).
3. **Repair what can be repaired safely and automatically**: boot loaders, boot sectors, partition tables, file systems, BCD/GRUB/systemd-boot configuration, initramfs, drivers that block boot, stuck updates, and broken packages.
4. **Diagnose hardware**: storage (SMART/NVMe), RAM, CPU/MCE, thermals, battery, CMOS/RTC, GPU/display, and network adapters.
5. **Use a small local AI model on the CPU** to interpret logs and error text, rank likely causes, pick from a fixed catalog of vetted repairs, and explain results in plain language.
6. **Keep everything on the USB stick**: OS, drivers, firmware, tools, model, and knowledge base. Nothing is downloaded at runtime.
7. **Fully open source and free to redistribute**, with reproducible builds.
8. **Automate as far as safety allows**: boot, scan, report, and auto-repair low-risk faults with no keystrokes.

### Non-goals (v1)

- Machines that fail POST (no firmware boot): nothing on a USB can run there. The knowledge base will still include beep and LED code references that a user can look up from another device.
- Apple Macs (T2 or Apple Silicon), Chromebooks, and phones.
- Windows on ARM and ARM64 Linux. These are planned for phase 5 (see §15).
- Malware removal and data recovery as a product. A malware scan is included, but it only reports (see docs/malware.md). PhotoRec and ddrescue are included as tools, but the AI won't try to drive forensic recovery.
- Shipping any Microsoft binaries (WinPE, bootmgr, DISM). These are not redistributable. See §8.1 for how Windows-native repairs are done anyway.

---

## 2. Key decisions

| Area | Decision | Why |
|---|---|---|
| Base OS | **Debian 13 "trixie" (stable)**, built with `live-build` | Microsoft-signed shim, signed GRUB, and signed kernel already exist, so Secure Boot works out of the box. Long support, huge driver coverage, and redistributable `non-free-firmware`. |
| Kernel | Debian signed kernel (6.12 LTS). Optional variant with the signed `trixie-backports` kernel for very new hardware. | Under Secure Boot every kernel module must be signed. Using Debian's signed kernel and modules avoids running our own shim and signing chain in v1. |
| Boot chain | shim (MS 3rd-party UEFI CA) → GRUB (Debian-signed) → Linux (Debian-signed). ISOLINUX/GRUB-pc for legacy BIOS. | Standard, audited path. |
| AI runtime | **llama.cpp** (MIT), CPU backend with runtime ISA dispatch (SSE4.2/AVX2/AVX-512) | Fastest portable CPU inference. Supports GGUF quantization and grammar/JSON-schema-constrained output. |
| AI model | 1.5–4B-parameter instruct model, Q4_K_M GGUF, permissive license (shortlist in §7.2) | Fits in about 1–2.5 GB and runs at usable speed on 4–8 GB machines. |
| AI role | **Advisor, not operator.** Deterministic collectors produce evidence, and the model ranks hypotheses and picks *playbooks by ID*. It never writes shell commands. | Safety, repeatability, and testability. |
| Orchestrator | Python 3.13 (Debian-packaged), typed, single package `revive` | Mature bindings: hivex, python-evtx, minidump, pyudev, and the llama.cpp server API. |
| UI | Text UI on the console (Python `curses`; Textual was dropped in Phase 1 to avoid a dependency) + headless/serial mode + optional LAN web view | Works with KMS failures, over serial, and for remote technicians. |
| Windows-native repair | **Hand off to the target's own WinRE** with an injected one-shot script. Native Linux implementations cover the rest. | Legal (no MS redistribution). Needs the recovery key on drives with BitLocker (§8.1). |
| Image | Hybrid ISO. On first boot it adds a `REVIVE-DATA` NTFS partition for logs, backups, and optional extras. | One file to download. NTFS is readable by Windows, by Linux (ntfs-3g), and by Windows Boot Manager (needed for the WinRE hand-off in §8.1), and it holds files over 4 GB (Windows ISOs, disk images). |

---

## 3. System architecture

```
┌──────────────────────────── USB stick ──────────────────────────────┐
│ ESP (FAT)  : shim, GRUB, memtest86+ (non-SB entry), boot menu      │
│ ISO9660    : kernel, initrd, filesystem.squashfs (OS + tools)      │
│              models/*.gguf, kb/ (knowledge base), playbooks/       │
│ REVIVE-DATA: created on first boot (NTFS): reports/, backups/,     │
│              user-supplied Windows ISO (optional), extra models    │
└─────────────────────────────────────────────────────────────────────┘

             boot ──► revive-init (systemd target)
                         │
        ┌────────────────┼──────────────────────────┐
        ▼                ▼                          ▼
  Hardware probe    Storage discovery          AI runtime (llama-server,
  (lshw, SMART,     (lsblk, blkid, GPT/MBR,    localhost only, loaded in
  EDAC, MCE,        RAID/LVM/LUKS/BitLocker,   background while scans run)
  sensors, RTC)     OS detection)                   │
        │                │                          │
        └──────► Evidence store (JSON, SQLite) ◄────┘
                         │
                 Rule engine (deterministic)
                 → findings with confidence
                         │
                 AI reasoner (constrained JSON)
                 → ranked causes + playbook IDs + explanation
                         │
                 Policy gate (risk level × mode × user consent)
                         │
                 Playbook executor (pre-backup → act → verify → rollback)
                         │
                 Report (HTML + JSON on REVIVE-DATA and, if possible,
                 a copy on the target disk) → reboot into the target OS
```

### Components

| Component | Responsibility |
|---|---|
| `revive-init` | systemd unit. Reads the kernel command-line mode (`revive.mode=auto|assist|diagnose`), starts the UI, and runs the pipeline. |
| `collectors/` | Read-only probes. Each emits typed `Evidence` records (source, raw excerpt, parsed fields). |
| `detectors/` | Finds installed OSes, boot modes, and boot-chain topology per disk. |
| `rules/` | Deterministic checks (`Evidence → Finding`). They cover about 80% of cases with no AI. |
| `reasoner/` | Builds a compact prompt (findings + top log excerpts + RAG snippets) and calls llama.cpp with a JSON schema. Validates the output. |
| `playbooks/` | Declarative YAML + Python actions: preconditions, risk, backup set, steps, verification, rollback. |
| `executor/` | Runs playbooks in a transaction-like wrapper and records everything. |
| `kb/` | Original-text knowledge base (error codes, symptoms, fixes) indexed with SQLite FTS5. |
| `report/` | HTML/JSON report, plus a QR code that encodes a short summary for phone capture. |

---

## 4. Boot chain and Secure Boot

### 4.1 v1 chain (no project-owned keys needed)

- **UEFI + Secure Boot:** `BOOTX64.EFI` = Debian's `shimx64.efi.signed` (Microsoft UEFI 3rd-party CA) → `grubx64.efi` (Debian-signed) → `vmlinuz` (Debian-signed). Kernel lockdown is enforced.
- **UEFI without Secure Boot:** same chain. Extra menu entries appear: Memtest86+, and kernels or modules that are not signed.
- **Legacy BIOS/CSM:** `isohybrid` MBR → GRUB i386-pc (or ISOLINUX) → same kernel.
- **IA32 UEFI** (old tablets): include `BOOTIA32.EFI` (Debian `grub-efi-ia32-signed` + `shimia32`) and an x86-64 kernel.

### 4.2 Secure Boot details to handle

1. **Microsoft CA rollover.** The 2011 Microsoft UEFI CAs expired in 2026, and new shims are signed by the *Microsoft UEFI CA 2023*. Firmware doesn't enforce certificate expiry, so 2011-signed shims still boot where the 2011 CA is in `db`. Newer machines (or machines whose `db` was updated) may trust only 2023. **Plan:** track Debian's `shim-signed` closely, test release candidates on firmware with only-2011, only-2023, and both in `db` (OVMF variable stores built for each in CI), and document any machine class that needs a specific build.
   *Phase 0 result (2026-12-21):* Debian 13's shim boots in OVMF with only the 2011 CAs, with only the 2023 CAs, and with both, and is refused when the 3rd-party CA is missing. Keep this matrix in CI so a future shim update can't silently drop one of them.
2. **SBAT and DBX revocation.** An old shim or GRUB will be refused once SBAT levels are raised. CI must fail the release if the bundled shim/GRUB SBAT generation is below the current revocation level. Every release rebuilds with the latest Debian security updates.
3. **"Secured-core" PCs** (some Lenovo, Microsoft Surface, and others) ship with the 3rd-party UEFI CA disabled. The boot menu can't fix this, so: a README section with per-vendor steps to enable "Allow Microsoft 3rd-party UEFI CA", and a printable one-page guide in the ISO root.
4. **Lockdown side effects.** Under Secure Boot the kernel blocks `/dev/mem`, MSR writes, unsigned kexec, some debugfs, and `flashrom` on internal flash. Hardware tools must degrade gracefully and report "limited by Secure Boot" instead of failing.
5. **Memtest86+ is not shim-signed.** Under Secure Boot, use the in-OS `memtester` + EDAC checks. Offer a Memtest86+ boot entry only when Secure Boot is off, or when the user has enrolled the project MOK (§4.3).

### 4.3 Phase 4 (optional): project-owned signing

- Create a SystemRevive signing key held in an HSM or offline YubiHSM. Submit our own shim through the [shim-review](https://github.com/rhboot/shim-review) process.
- Benefits: we can ship a custom kernel with out-of-tree modules (ZFS, vendor RAID), sign Memtest86+ and wimboot, and get faster kernel updates.
- Until then, offer an **opt-in MOK enrollment entry** (mokutil + MokManager) for power users who want ZFS/Memtest86+ under Secure Boot.

---

## 5. Base OS, drivers, and firmware

### 5.1 Build contents

Minimal Debian live system: no desktop, `systemd`, `udev`, `NetworkManager` (disabled by default), `kmscon` or `fbterm` for a Unicode console, and a `curses` UI. Target compressed squashfs size: **≤ 1.3 GB** including tools.

### 5.2 Kernel drivers (all from Debian's signed module set)

| Class | Drivers / notes |
|---|---|
| NVMe / SATA | `nvme`, `ahci`, **`vmd`** (Intel VMD; very common on 11th-gen+ laptops, without it disks are invisible), `ata_piix`, `pata_*` |
| Intel RST RAID | `mdadm` with IMSM metadata; detect and assemble read-only first |
| HW RAID / HBA | `megaraid_sas`, `mpt3sas`, `hpsa`, `smartpqi`, `aacraid`, `arcmsr`, `mpi3mr` |
| eMMC / SD / UFS | `sdhci-pci`, `sdhci-acpi`, `mmc_block`, `ufshcd-pci` (budget laptops boot from eMMC or UFS) |
| USB / Thunderbolt | `xhci`, `uas`, `usb-storage`, `thunderbolt`/USB4 |
| Virtualization | `virtio_*`, `hv_storvsc`/`hv_netvsc`, `vmw_pvscsi`, `xen-blkfront` (recovering VMs is a real use case) |
| Input | `hid-generic`, **`i2c-hid-acpi`** (many laptop keyboards and touchpads are I²C; without it the built-in keyboard is dead), `intel-lpss`, `pinctrl-*` |
| Graphics | `i915`, `xe`, `amdgpu`, `nouveau`, `simpledrm` fallback. Boot menu entries for `nomodeset` and text-only. |
| Network (optional) | `e1000e`, `igb`, `igc`, `r8169`, `r8125` (in mainline as r8169), `iwlwifi`, `ath11k`/`ath12k`, `mt76`, `rtw88`/`rtw89`, `brcmfmac` |
| File systems | `ext4`, `xfs`, `btrfs`, `f2fs`, `vfat`, `exfat`, `ntfs3` (read), `hfsplus` (read), `udf`, `iso9660`, `squashfs`, `overlay` |
| Block layers | `dm-crypt`, `dm-raid`, `dm-thin`, `dm-cache`, `md`, `bcache`, `loop` |

### 5.3 Firmware

Include `firmware-linux-nonfree`, `firmware-misc-nonfree`, `firmware-iwlwifi`, `firmware-realtek`, `firmware-atheros`, `firmware-amd-graphics`, and `intel-microcode`/`amd64-microcode`.
These blobs are freely redistributable but **not open source**. Publish two editions:
- **SystemRevive** (default): includes firmware, for the best hardware coverage.
- **SystemRevive-Libre**: no non-free firmware (smaller; some Wi-Fi and GPU features lost).

### 5.4 User space

Python 3 + `hivex`, `python3-evtx`, `python3-minidump` (vendored if not in Debian), `pyudev`, `textual`, `jinja2`, `pydantic`. See §10 for the full tool list.

---

## 6. USB layout and size budget

| Item | Size (approx.) |
|---|---|
| Kernel + initrd (x86-64 + ia32 boot files) | 120 MB |
| squashfs (OS, tools, Python, llama.cpp builds) | 1.1–1.3 GB |
| Knowledge base + playbooks + embeddings | 50–150 MB |
| Model for 2–6 GB of memory (**Lite** edition: only this one), 1B Q4_K_M | 1.0 GB |
| Second model of the **Standard** edition for ≥ 6 GB, 4B Q4_K_M | 2.7 GB |
| **ISO total** | **Lite ≈ 1.9 GB / Standard ≈ 4.7 GB** |
| REVIVE-DATA (rest of stick) | ≥ 2 GB recommended |

Minimum stick size: **8 GB** (16 GB recommended so there's room to back up partitions and copy a Windows ISO).

### Memory tiers (detected at boot)

| RAM | Behavior |
|---|---|
| < 2 GB | No AI. Rules only. Report says so. |
| 2–6 GB | Lite model, context 4k, mmap from USB (no `toram`) |
| ≥ 6 GB | Standard model, context 4k (prompts stay under 2k) |
| ≥ 12 GB | Option to copy the whole system to RAM (`toram`) so the stick can be pulled out and used for imaging |

---

## 7. AI subsystem

### 7.1 Principles

1. **Deterministic first.** Rules handle known patterns (for example, "BCD missing" or "fstab UUID not found") with no model call. The model handles ambiguous, unstructured, or multi-cause situations and explains the result.
2. **Closed action space.** Model output is a JSON object validated against a schema. It may only reference `playbook_id`s and `evidence_id`s that exist in the current session. Unknown IDs mean the output is rejected and the rule-only result is used.
3. **Short outputs.** Prompts are designed so responses are under about 300 tokens. On a slow dual-core at 3–5 tokens/s that is still about a minute.
4. **No network, no telemetry.** `llama-server` binds to `127.0.0.1` only.
5. **Every AI claim is grounded:** each hypothesis must cite evidence IDs. The UI shows the underlying log line.

### 7.2 Model selection

Shortlist to benchmark (all permissively licensed as of writing; **re-verify the license and refresh the list at each release**, because small models improve fast):

| Model | Params | License | Role |
|---|---|---|---|
| Qwen3-1.7B-Instruct | 1.7B | Apache-2.0 | Lite candidate |
| Qwen3-4B-Instruct | 4B | Apache-2.0 | Standard candidate |
| Phi-4-mini-instruct | 3.8B | MIT | Standard candidate |
| SmolLM3-3B | 3B | Apache-2.0 | Standard candidate |
| IBM Granite (latest small instruct) | 1–3B | Apache-2.0 | Both |

Avoid models with custom or restrictive licenses (for example, Llama Community License, Gemma Terms, Qwen Research License on Qwen2.5-3B) so the image stays plainly redistributable.

**Chosen in Phase 3** (scores in [docs/ai.md](docs/ai.md)): Qwen3.5-4B for Standard, and Granite 4.0 1B, fine-tuned here,
for Lite. Both are Apache-2.0; part of the fine-tuning texts are CC BY-SA and CC BY (see §13).

**Selection is by benchmark, not reputation.** Use the evaluation suite in §7.6, and pick the best accuracy per GB per token/s.

### 7.3 Fine-tuning (LoRA, merged before quantizing)

- **Data source 1: the fault-injection harness (§12).** Thousands of real VM runs where the injected fault is known yield (evidence bundle → correct cause + playbook) pairs. These are real logs, labelled automatically.
- **Data source 2:** hand-written cases from technician experience, plus public-domain or permissively licensed bug reports (license checked per source).
- **Data source 3:** synthetic variants (different disk layouts, languages, locales, and log noise).
- Train on GPU (outside the image), merge LoRA, quantize to Q4_K_M and Q5_K_M, and publish the training data, scripts, and weights in a separate repo.

### 7.4 Retrieval (RAG)

- `kb/` holds **original** articles written by the project (not copied from vendor docs) for each Windows stop code, boot error code, Linux boot failure message, and SMART attribute.
- Index: SQLite FTS5 (BM25) always; optional small embedding model (e.g., a 30M-parameter MIT/Apache embedder in GGUF) for fuzzy matching of error text the user types in.
- The top 3–5 snippets go into the prompt.

### 7.5 Prompt and contract

```jsonc
// Model must return exactly this shape (enforced by llama.cpp JSON-schema grammar)
{
  "hypotheses": [
    {"cause_id": "win.bcd.missing", "confidence": 0.82,
     "evidence": ["ev-0042", "ev-0057"], "explanation": "..."}
  ],
  "recommended_playbooks": ["win.boot.rebuild_bcd", "fs.ntfs.check"],
  "questions_for_user": ["Do you have the BitLocker recovery key?"],
  "summary_for_user": "..."
}
```

**As built (Phase 3):** the model returns less than this, because every token costs time on an old PC: one cause, its
evidence, one sentence, and high/medium/low. Code adds the next candidates from the rules, a fixed question if the answer
is "unknown", and the playbooks, only for causes a check confirmed.

Post-validation: confidence is clamped, IDs are checked against the session, and conflicting playbooks are resolved by the policy engine, not the model.

### 7.6 Evaluation (CI gate)

- Held-out fault scenarios (never used in training), with metrics: top-1/top-3 cause accuracy, playbook precision (no harmful picks), schema-valid rate, and latency at 4 threads.
- **Release gate:** no "harmful playbook" picks on the held-out set, and accuracy must not regress against the previous release.

### 7.7 Optional, opt-in only

A "bring your own model" slot on REVIVE-DATA (bigger GGUF), or an explicitly configured LAN endpoint (for example, a technician's Ollama server). Both are off by default and shown in the report when used.

---

## 8. Diagnosis and repair coverage

Each item below is a **playbook** with: preconditions, risk class (R0 read-only, R1 reversible, R2 reversible with backup, R3 potentially destructive), backup set, steps, verification, and rollback.

### 8.1 Windows: how native repairs are done without shipping Microsoft code

Three tiers, tried in order of what's available:

1. **Linux-native offline repair (always available).** Edit registry hives with `hivex`, read logs with `python-evtx`, parse minidumps, use `ntfs-3g` for file access, run an *offline bcdboot equivalent* (see below), and use `ms-sys` for MBR/VBR code.
2. **WinRE hand-off (preferred for deep repairs).** Most Windows installs have `winre.wim` on a recovery partition.
   - Use `wimlib` to add `winpeshl.ini` + a script to it where it lies. Adding only appends to the file, so it can be put back exactly. *(Changed 2026-12-25: a copy on REVIVE-DATA was the plan, but UEFI firmware that goes straight to the internal disk doesn't switch on USB sticks, and Windows' boot manager then stops with 0xc000000e. The copy is only used when the recovery system lies on the damaged drive itself.)*
   - Add a **one-time** BCD boot entry (ramdisk) on the target's ESP that points to it, and set `bootsequence`.
   - Reboot. WinRE runs the scripted repairs (`chkdsk /f /r`, `sfc /scannow /offbootdir /offwindir`, `DISM /image /cleanup-image /restorehealth` or `/revertpendingactions`, `bcdboot`, `bootrec`).
   - It writes logs to REVIVE-DATA, removes the BCD entry, and reboots. The stick comes first in the firmware's order until SystemRevive has read the results and put the old order and the recovery image back.
   - **BitLocker:** Windows unlocks the drive by itself only for an unchanged recovery image, whose checksum is stored in the drive ("Trusted WIM Boot"). With our script in it, the recovery key has to be typed. *(Corrected 2026-12-25; the plan had assumed that the TPM unlocks it.)*
3. **User-supplied Windows media (optional).** If WinRE is missing or broken, the user can put an official Windows ISO (free download from Microsoft) on REVIVE-DATA. The recovery system in its `install.wim` is used the same way, and single files are taken from there. We never redistribute it. *(Changed 2026-12-25: DISM can't read an ISO from its recovery system, and copying `install.wim` would need another 7 GB on the stick. Taking the exact files that Windows' log names does the same, and their checksums can be checked against this PC's own catalogues.)*

**Offline bcdboot (Linux implementation):** copy `\Windows\Boot\EFI\*` from the target's own Windows folder to `ESP\EFI\Microsoft\Boot\`. Build a BCD from the target's own `\Windows\System32\config\BCD-Template` with hivex, setting the device/osdevice elements to the partition and disk GUIDs (GPT) or signature and offset (MBR). Register the NVRAM entry with `efibootmgr`. This needs extensive VM testing across Windows builds before it is enabled by default (until then it's R3, confirm-only).

### 8.2 Windows playbooks

| Symptom / evidence | Detection | Playbook |
|---|---|---|
| `0xc000000e`, `0xc0000098`, "BOOTMGR is missing", missing/empty BCD, ESP missing or unformatted | ESP scan, hivex BCD parse | Rebuild ESP boot files + BCD (offline bcdboot, or WinRE `bcdboot`) |
| No Windows Boot Manager NVRAM entry, wrong boot order | `efibootmgr -v` | Recreate NVRAM entry / fix order (R1) |
| Legacy MBR boot code missing or overwritten (e.g., by an old GRUB) | MBR signature check | `ms-sys --mbr7` / `ntfs` VBR rewrite (R2) |
| Corrupt or dirty NTFS | `ntfsinfo`, dirty bit, `$LogFile` state | Linux: read-only check plus set dirty flag. WinRE: `chkdsk /f` (and `/r` only if the disk is healthy) |
| `INACCESSIBLE_BOOT_DEVICE` (0x7B) after an AHCI/RAID/VMD switch or storage driver update | SYSTEM hive service start values vs. controller | Set `storahci`/`stornvme`/`iaStorVD` `Start=0` and clear `StartOverride` (R2) |
| BSOD loop caused by a specific driver | Minidump: bug check + faulting module; `System.evtx` | Disable that driver service (`Start=4`) or roll back via WinRE (R2) |
| Boot loop after Windows Update, `pending.xml` present | WinSxS pending ops, CBS log, Setup event log | WinRE `DISM /revertpendingactions`, then uninstall the last LCU if needed (R2) |
| `0xc000021a`, `CRITICAL_PROCESS_DIED`, SFC-class corruption | CBS.log, SrtTrail.txt | WinRE `sfc` + `DISM /restorehealth` (source: WinRE/ISO) |
| Corrupt registry hive | hivex parse failure | Restore from `RegBack` (if enabled) or from the newest **Volume Shadow Copy** via `libvshadow` (R2) |
| Hibernated / Fast Startup volume (unsafe to mount read-write) | `hiberfil.sys` header | Mount read-only. Removing the hibernation file needs explicit consent (open work is lost). |
| Disk full (boot hangs at updates) | free space | Suggest a cleanup list (temp, SoftwareDistribution download cache); R1 with listing |
| Startup Repair keeps failing | `SrtTrail.txt` root cause line | Map to the playbook above; AI explains |
| Boot hangs with no error | `ntbtlog.txt` (enable boot logging via BCD), Kernel-Power 41, WHEA events | Enable boot logging, reboot, re-analyse (R1) |

### 8.3 BitLocker handling (mandatory flow)

1. Detect a BitLocker volume (`cryptsetup isBitlk`), protector types, and whether a TPM protector exists.
2. **Before any change to the ESP, BCD, or boot order**, warn that BitLocker may ask for the recovery key on the next boot. Ask the user to confirm they have it (it can be found at aka.ms/recoverykey for Microsoft accounts).
3. To read the volume from Linux: `cryptsetup bitlk open` with the recovery password typed by the user (fallback: `dislocker`). The key is held in RAM only, never logged or saved.
4. With no key: limit Linux-side work to unencrypted partitions (ESP, recovery). Windows' own Startup Repair, started unchanged, is the only way in then.

### 8.4 Linux playbooks

| Symptom / evidence | Playbook |
|---|---|
| `grub rescue>`, "unknown filesystem", missing `grub.cfg` | Chroot (bind `/dev /proc /sys /run /sys/firmware/efi/efivars`), `grub-install` + `update-grub`/`grub2-mkconfig` (distro-aware) |
| systemd-boot entries broken | `bootctl install` / regenerate entries (`kernel-install`) |
| No NVRAM entry, or the entry points to a missing `shimx64.efi` | `efibootmgr` recreate. Install the `\EFI\BOOT\BOOTX64.EFI` fallback copy (R1). |
| `VFS: Unable to mount root fs`, dracut timeout, missing initramfs | Rebuild initramfs (`update-initramfs`, `dracut -f --regenerate-all`, `mkinitcpio -P`). Check that the root UUID and required modules match. |
| Emergency mode from a bad `/etc/fstab` (UUID changed, disk removed) | Rewrite the bad entry by UUID, or add `nofail` (R2 with backup). Show the diff. |
| Dirty / corrupt file system | ext*: `e2fsck -f -y`; XFS: `xfs_repair` (log replay by mount first; `-L` only with consent); btrfs: `btrfs check` read-only → `btrfs rescue` (`zero-log`, `super-recover`) → `--repair` **only R3 with explicit consent**; F2FS: `fsck.f2fs`; FAT: `fsck.fat -a` |
| Broken package state / half-finished upgrade | Chroot: `dpkg --configure -a`, `apt -f install`, `dnf distro-sync`, `pacman -Syu` (offline only where packages are cached) |
| Kernel update broke boot | Set the default boot entry to the previous kernel (GRUB `savedefault` / `grubby`) |
| Black screen / GPU driver | Add `nomodeset`, or blacklist the problem module in the boot config (R1) |
| SELinux denials at boot | `touch /.autorelabel` (R1) |
| Root disk full | Report the largest directories, offer journal vacuum and package cache cleanup |
| Failed critical unit | Read the previous boot from `journalctl --directory`. AI summarizes the failing units. |
| LUKS root | Ask for the passphrase. `cryptsetup open` read-only first. Check `crypttab`/initramfs hooks. |
| LVM / mdadm | `vgscan`/`vgchange -ay`, `mdadm --assemble --scan --readonly`. Report degraded arrays and never auto-rebuild. |

Distro detection: `/etc/os-release` + package manager + boot loader present. Playbooks are parameterized per family (debian, rhel, arch, suse).

### 8.5 Boot sector and partition table

| Fault | Tool / action |
|---|---|
| Damaged primary GPT header or table (backup intact) | `sgdisk` verify → restore from backup (R2) |
| Protective MBR wrong / hybrid MBR mess | `sgdisk`/`gdisk` repair (R2) |
| Lost or deleted partitions | `testdisk` in log/analyse mode → propose a table → **confirm only** (R3) |
| NTFS boot sector damaged | Restore from the backup boot sector (last sector of the partition), `testdisk` (R2) |
| FAT/ESP boot sector damaged | `fsck.fat` with backup boot sector. Recreate the ESP if unrecoverable (R3). |
| MBR boot code (BIOS systems) | `ms-sys` (Windows), `grub-install --target=i386-pc` (Linux), `syslinux` MBR as neutral option |
| Active flag missing (BIOS + MBR) | `sfdisk --activate` (R1) |
| ESP too small for new boot files | Report only; resizing is R3 and manual |

**Always first:** save LBA 0–2047 and the last 1 MiB of every disk touched to REVIVE-DATA, along with `sgdisk --backup` and `sfdisk -d` dumps.

### 8.6 Hardware diagnostics

| Area | Tools | What's flagged |
|---|---|---|
| Storage health | `smartctl -x`, `nvme smart-log`/`error-log`, kernel I/O errors in `dmesg` | Reallocated/pending sectors, media errors, CRC errors (suggests the cable), NVMe percentage used, critical warnings. **A failing disk switches the whole session to "clone first" mode (§9).** |
| Surface scan | `badblocks -sv` (read-only), `ddrescue` to null with mapfile | Unreadable regions, slow sectors |
| RAM | `memtester` (in-OS, SB-compatible), EDAC/`rasdaemon` counts, Memtest86+ boot entry (SB off or MOK) | Bit errors, correctable ECC error trends |
| CPU / MCE | `rasdaemon`, `dmesg` MCE decode, `stress-ng --cpu` short burst, `/proc/cpuinfo` | Machine checks, thermal throttling, WHEA events read from the Windows logs |
| Thermals / fans | `lm-sensors`, `stress-ng` 60 s ramp | Overheating under load, fan RPM 0 |
| Battery | `upower`, `/sys/class/power_supply` | Wear level, cycle count, unable to charge |
| RTC / CMOS | RTC time vs. last journal/event-log time | CMOS battery likely dead (clock reset to firmware epoch). This causes TLS and Secure Boot oddities. |
| Firmware config | `mokutil --sb-state`, `efivar`, `dmidecode`, TPM presence (`tpm2_getcap`) | SATA mode changed (AHCI↔RAID/VMD), SB state, TPM disabled, CSM toggled. These are common causes of sudden no-boot. |
| GPU / display | `lspci`, `drm` info, `edid-decode` | GPU not detected, no EDID / panel link |
| Network | `ethtool`, `iw` | NIC/PHY present, link state (helps with "no internet after boot") |
| USB / ports | `lsusb -t`, `dmesg` | Over-current, enumeration failures |
| Windows-side hardware history | WHEA-Logger, Disk 7/11/51/153, Ntfs 55/98, Kernel-Power 41 from offline `System.evtx` | Hardware errors Windows already recorded before it stopped booting |

The rule engine correlates evidence (for example, NTFS corruption + SMART pending sectors → hardware cause, not an OS cause) so the AI and the report don't blame software for a dying disk.

---

## 9. Safety model

1. **Read-only by default.** All disks are set to read-only with `blockdev --setro` at discovery. A playbook lifts this per device only for the duration of an approved step.
   *Phase 0 finding (2026-12-21):* `-o ro` is not enough. Mounting ext4, XFS or btrfs read-only still replays the journal and writes to the disk. Stock live-boot did exactly that while searching for the USB stick, so `9999-systemrevive.sh` replaces its search. Collectors must set the block device read-only *before* mounting, or mount with `noload` / `norecovery` / `rescue=nologreplay`.
2. **Risk classes and modes:**

   | Mode | R0 read | R1 reversible | R2 with backup | R3 destructive |
   |---|---|---|---|---|
   | `diagnose` | auto | — | — | — |
   | `assist` (default) | auto | confirm | confirm | confirm + type "YES" |
   | `auto` | auto | auto | auto | **never** (listed in the report) |
   | `auto` + signed policy file | auto | auto | auto | only the specific playbooks listed in the policy |

4. **Backups before every write:** boot sectors, partition tables, the ESP (whole FAT image if under 1 GB), BCD, changed registry hives, `/etc/fstab`, `grub.cfg`, and the boot loader directory. Stored on REVIVE-DATA with a manifest, plus a one-command undo (`revive undo <session> <step>`).
3. **Failing-disk rule:** if SMART or I/O errors show a failing disk, no repair runs on it. The tool offers `ddrescue` cloning to another disk or an image file first, then runs repairs on the clone.
5. **Verification after each step:** re-run the detector that triggered the playbook. If the fault isn't gone, roll back and stop.
6. **Dry run** for every playbook (prints the exact actions).
7. **Secrets** (BitLocker keys, LUKS passphrases) live only in memory and are redacted from logs and reports.
8. **Full audit log** of every command, exit code, and stdout/stderr hash on REVIVE-DATA.

---

## 10. Bundled tool inventory

| Category | Packages (license) |
|---|---|
| Partitioning | `gdisk`/`sgdisk` (GPL-2), `fdisk`/`sfdisk` (util-linux, GPL-2), `parted` (GPL-3), `testdisk` (GPL-2+) |
| Boot | `grub-efi-amd64-signed`, `grub-pc-bin`, `shim-signed`, `efibootmgr`, `efivar`, `mokutil`, `ms-sys` (GPL-2), `syslinux`, `os-prober` |
| File systems | `e2fsprogs`, `xfsprogs`, `btrfs-progs`, `f2fs-tools`, `dosfstools`, `exfatprogs`, `ntfs-3g` (GPL-2), `hfsprogs` |
| Block / crypto | `cryptsetup` (GPL-2, LUKS + BitLocker), `dislocker` (GPL-2), `lvm2`, `mdadm`, `thin-provisioning-tools` |
| Windows offline | `hivex` (LGPL-2.1), `chntpw` (GPL-2), `wimlib` (GPL-3/LGPL-3), `libvshadow`/`vshadowmount` (LGPL-3), `python-evtx` (Apache-2.0), `minidump` (MIT) |
| Malware scan (reports only) | `clamav` (GPL-2), without signatures |
| Imaging / recovery | `gddrescue` (GPL-3), `partclone` (GPL-2), `photorec` (GPL-2+), `rsync` |
| Hardware | `smartmontools`, `nvme-cli`, `memtester`, `memtest86+`, `rasdaemon`, `stress-ng`, `fio`, `lm-sensors`, `dmidecode`, `lshw`, `hwinfo`, `pciutils`, `usbutils`, `edid-decode`, `upower`, `tpm2-tools` (all GPL/LGPL/BSD) |
| AI | `llama.cpp` (MIT), model GGUF (Apache-2.0/MIT), SQLite FTS5 (public domain) |
| Network (off by default) | `NetworkManager`, `iw`, `wpasupplicant`, `openssh-server` (for remote technician, key-only, opt-in) |
| UI | `textual` (MIT), `kmscon` or `fbterm`, `qrencode` |

Distro-specific repair tools (dracut, mkinitcpio, grubby) are run **inside the target's chroot**, so they always match the target's own versions. The rescue disk doesn't have to carry every distro's tooling.

---

## 11. Automation and user experience

### Boot menu (GRUB)

1. **SystemRevive: Automatic** (default after 10 s): `revive.mode=auto`
2. SystemRevive: Guided (assist)
3. SystemRevive: Diagnose only (no writes)
4. Safe graphics (`nomodeset`) / Text only / Serial console (`console=ttyS0,115200`)
5. Copy to RAM (`toram`)
6. Memtest86+ (shown only when Secure Boot is off)
7. Enroll SystemRevive MOK (phase 4)
8. Boot first internal disk

### Automatic flow

```
boot → hardware probe (30–90 s) → storage + OS discovery → collectors
     → rules → AI reasoning (model loaded in parallel) → plan
     → policy gate → execute R0–R2 fixes with backups → verify
     → write report (USB + target disk if writable)
     → show summary + QR code → countdown → reboot into the repaired OS
```

- The **user can type or paste the error text** they saw ("0xc0000225", "grub rescue", a BSOD stop code). This is optional input that is mapped against the KB.
- **Unattended technician mode:** a `revive-policy.yaml` on REVIVE-DATA (signed with the technician's own minisign key) preselects modes, allowed R3 playbooks, and the report destination. This is useful when servicing many PCs.
- **Exit codes / beeps** for headless use: different console beep patterns for "fixed", "needs attention", and "hardware fault".

---

## 12. Build system, CI, and testing

### 12.1 Build

- `make iso EDITION=standard|lite|libre`: runs `live-build` inside a pinned Debian container (Docker/Podman) with a snapshot.debian.org timestamp for **reproducible builds**.
- llama.cpp is built in the container with `GGML_CPU_ALL_VARIANTS=ON` + `GGML_BACKEND_DL=ON`, so a single binary picks the best CPU path at runtime.
- Models are fetched by checksum from a pinned release, verified, and copied into the ISO tree.
- Outputs: `.iso`, `.iso.sha256`, `.iso.minisig`, an SPDX SBOM (`syft`), and a **corresponding-source** bundle (all Debian source packages + our source) for GPL compliance.

### 12.2 Test harness (the most important investment)

**QEMU + OVMF + swtpm** VM matrix, driven by Python (pytest):

- Firmware variants: OVMF SB-off, SB-on with only the 2011 CA, SB-on with only the 2023 CA, SB-on with both, SeaBIOS legacy, and IA32 UEFI.
- Guest images: Windows 10 22H2, Windows 11 (current), Server 2022/2025 (Microsoft **evaluation** media, licensed for testing and *never* redistributed; built on a self-hosted runner), Ubuntu LTS, Debian, Fedora, Arch, openSUSE, and Rocky/Alma. Include LUKS, LVM, btrfs, mdadm, and BitLocker variants.
- **Fault injector** library (each fault is a function plus an expected playbook):
  - delete or corrupt BCD, wipe ESP, delete NVRAM entry, zero MBR code, corrupt the primary GPT
  - set `stornvme Start=4`, inject a bad boot driver, leave `pending.xml`, corrupt the SYSTEM hive
  - dirty NTFS / ext4 / XFS / btrfs, wrong fstab UUID, delete the initramfs, break grub.cfg, half-installed kernel package
  - simulated failing disk (`qemu` blkdebug error injection), simulated RAM error (EDAC fake), RTC set to 2000-01-01
- Each test: inject → boot SystemRevive ISO in `auto` mode → assert the report's diagnosis → reboot the guest → assert it reaches the login screen or `multi-user.target` (screen OCR or a guest agent).
- The same runs feed the **fine-tuning dataset** (§7.3) and the **model evaluation set** (§7.6), using different seeds for training and evaluation.

### 12.3 Real hardware lab

A small, rotating test bench: an older BIOS-only PC, an Intel VMD laptop, an AMD laptop, a Secured-core laptop, an eMMC budget laptop, a server with a MegaRAID controller, and Surface-class hardware. Community hardware reports come in through a `revive --hw-report` command that produces an anonymized JSON file for issues.

### 12.4 CI pipeline (GitHub Actions + self-hosted runner)

1. Lint, type-check (mypy), and unit tests (playbook logic against fixture images).
2. Build the ISO (all editions).
3. Boot smoke test on every firmware variant.
4. Linux fault matrix (hosted runners with KVM).
5. Windows fault matrix (self-hosted runner, nightly).
6. Model evaluation gate.
7. SBAT/DBX check, license scan (`reuse lint`, `scancode`), SBOM.
8. Sign checksums (minisign + GPG) → GitHub Release + mirrors.

---

## 13. Distribution and licensing

- **Licenses:** project code GPL-3.0-or-later. Knowledge base text CC-BY-SA-4.0. Model weights keep their upstream license; before the fine-tuned Lite model is published, settle whether the CC BY-SA forum texts it learned from affect that. Fine-tune data and scripts are published separately.
- **Release artifacts:** ISO (Standard, Lite, Libre), checksums, signatures, SBOM, source bundle, and a `CHANGELOG` that lists the shim/GRUB/kernel versions and SBAT levels.
- **Writing to USB:** documented for Rufus (DD mode), balenaEtcher, Fedora Media Writer, `dd`, and GNOME Disks. Ventoy works but needs Ventoy's own Secure Boot MOK enrollment (documented).
- **Updates:** a new ISO every month or on any Debian security update to shim, GRUB, or the kernel. An optional `revive-update` command can refresh the model or KB onto REVIVE-DATA from a verified signed bundle (user-triggered only).
- **Trademark hygiene:** don't use Microsoft or distro logos. Windows and other trademarks are mentioned descriptively only.
- **Privacy:** no telemetry. Reports stay on the USB unless the user copies them.

---

## 14. Repository layout

```
SystemRevive/
├── PLAN.md
├── README.md, LICENSE, CONTRIBUTING.md, SECURITY.md
├── build/
│   ├── Containerfile              # pinned Debian build env
│   ├── live-build/                # auto/config, package lists, hooks, includes.chroot
│   ├── grub/                      # menu, themes
│   └── Makefile
├── revive/                        # Python package (orchestrator)
│   ├── collectors/  detectors/  rules/  reasoner/
│   ├── playbooks/   executor/   policy/  report/   ui/
│   └── winre/                     # WinRE hand-off scripts + wimlib injection
├── kb/                            # original Markdown articles + build-index script
├── model/                         # model manifest (URL, sha256, license), prompts, JSON schemas
├── training/                      # dataset builder, LoRA scripts (runs off-image)
├── tests/
│   ├── unit/
│   ├── fixtures/                  # small disk images with known faults
│   └── vm/                        # QEMU harness, fault injectors, guest image recipes
└── docs/                          # user guide, Secure Boot guide, hardware compatibility list
```

---

## 15. Roadmap

| Phase | Scope | Exit criteria |
|---|---|---|
| **0. Foundations** (wk 1–3) | Repo, build container, live-build ISO that boots under SB on/off/BIOS, QEMU harness skeleton | ISO boots on all OVMF variants and 3 real machines |
| **1. Diagnose-only MVP** (wk 4–10) | Collectors, OS detection, hardware diagnostics, rules for the top 30 faults, HTML report, TUI | Correct diagnosis on ≥ 90% of the Linux fault matrix and ≥ 80% of the Windows matrix, with no writes |
| **2. Safe repairs** (wk 11–18) | Executor, backup/undo, R1/R2 playbooks for Linux boot + file systems + GPT/MBR + Windows registry/NVRAM | Guests boot again after ≥ 85% of injected faults. Zero data-loss incidents in the matrix. |
| **3. AI integration** (wk 12–22, parallel) | llama.cpp packaging, model benchmarks, KB v1 (≥ 200 articles), constrained reasoning, dataset generation, first LoRA | AI beats rules-only on ambiguous cases. Zero harmful picks on the eval set. Response time under 90 s on a 4-core 2015-era CPU. |
| **4. Windows deep repair** (wk 18–28) | WinRE hand-off, offline bcdboot, BitLocker flow, user-ISO path, minidump/evtx analysis | Windows matrix (incl. BitLocker+TPM VMs) boots after repair in ≥ 85% of cases |
| **5. Hardening & 1.0** (wk 28–34) | Hardware lab, docs, translations (UI + KB), reproducibility check, security review, 1.0 release | Reproducible ISO hashes, signed release, public hardware compatibility list |
| **6. Post-1.0** | Own shim via shim-review (custom kernel, ZFS, signed Memtest86+), ARM64 (Windows on ARM, ARM Linux), PXE/network boot edition, more languages | — |

Rough effort for 1.0: 2–3 core developers + 1 part-time ML engineer + community testers, about 8 months.

**Phase 1 result (2026-12-21).** The engine diagnoses all 106 matrix disks correctly on disk images, and the same disks
when the real ISO boots next to them in QEMU, without changing them. That is after tuning. On their first run, before any
fix, it got 49 of 59 Linux cases (83%) and 45 of 47 Windows cases (96%); see [docs/diagnosis.md](docs/diagnosis.md).
Open before Phase 1 can be called finished: a real Windows installation (Windows cases are fixtures so far), failing
hardware, distributions other than Debian, and real PCs.

**Phase 2 result (2026-12-22).** Repairs run on a copy-on-write layer in RAM, are checked by a full second diagnosis, and
only then written, after the old blocks were saved on the stick. Of the 53 Linux faults that stop a PC, 52 are repaired
and the guest starts again (48 automatically, 4 after an explicit OK); 48 on the first try. No case lost or changed an
unrelated file, and undo restored every disk bit for bit. Of 49 Windows cases 14 are repaired; most of the others need the
BCD and system-file work of Phase 4. See [docs/repair.md](docs/repair.md). Open: the exit criterion is met for Linux only.
A real Windows installation, other distributions and real PCs are still untested.

**Phase 3 result (2026-12-22).** llama.cpp, two models, 209 knowledge base articles, constrained answers, an evaluation
set of 60 + 110 cases, training data from the fault harness, and a first LoRA (Lite model: 57% to 66%). On the held-out
cases the right cause comes first in 71% (Standard) and 66% (Lite), against 53% for rules with knowledge search and 36% for
the Phase 2 rules. No harmful pick. With half the processor time of 4 cores, the Standard model needs about a minute
including loading. See [docs/ai.md](docs/ai.md). Open: the cases were written by an AI assistant, not collected from
users; no 2015 PC was tested; the fine-tuned model isn't published yet, so builds elsewhere fall back to the original, which is hardly better than no AI.

**Second fine-tuning (2026-12-22).** The Lite model was trained again on 4,600 examples, partly from a pool of
946 real forum posts and support articles. Right cause first: 70% (before 66%) and 58% (50%) on the two sets of written cases, and 64%
(28%) on 160 real forum posts; the Standard model gets 71%, 51% and 35%. No harmful pick. Nearly all of the gain is that
it now says "unknown" when the text doesn't show the cause; it isn't better at naming causes. Open: no person has
checked the labels; the list lacks causes for "Windows replaced GRUB in the MBR" and "wrong or two active partitions";
the model isn't published.

**Wider Windows checks (2026-12-23).** Damaged program files, registry files and settings, event logs, crash dumps, signs of
malware, and an optional ClamAV scan. All of them only report. See [docs/diagnosis.md](docs/diagnosis.md) and
[docs/malware.md](docs/malware.md). Open: tried on one real Windows only; the crash dump reader has never seen a real dump;
the malware scan was tried with the official signatures, but not with real malware; the setup log isn't read.

**Encrypted drives (2026-12-23).** BitLocker and LUKS drives can be unlocked with their key (part of §8.3), and since 2026-12-24 also
repaired inside, as an experiment without a real PC. See [docs/diagnosis.md](docs/diagnosis.md) and [docs/repair.md](docs/repair.md).

**Phase 4, first part (2026-12-25).** Boot files, BCD and Windows' program files are restored offline from the installed Windows
itself. In the stand-in matrix 36 of 49 Windows faults are repaired (before: 14). A real Windows 11 (build 26200) in a virtual
machine started again after all 16 faults in UEFI and all 11 in BIOS mode. See [docs/repair.md](docs/repair.md). Open: only that one
version and no real PC, so rebuilding the BCD still asks first; user-supplied Windows media, and BitLocker with a TPM.

**Phase 4, second part (2026-12-25).** The hand-off to Windows' own recovery system (§8.1) runs `chkdsk`, DISM and `sfc`, and takes back
unfinished updates. On real Windows 11 guests it repaired a marked drive, a destroyed folder list and file table, damaged
program files, and an update cut off by a power failure, in UEFI and mostly also in BIOS mode. The way there and back was tested with the real ISO.
Also new: drives that Windows didn't close properly can be repaired, because the kernel's NTFS driver completes their journal first.
See [docs/repair.md](docs/repair.md).

**Phase 4, third part (2026-12-25).** A Windows ISO on the stick, or an installation stick, supplies files that the PC has no good copy
of, and a recovery system if the PC's is missing or damaged. A file is taken only in the PC's exact version, and only if the PC's own lists
or Windows' log confirm its checksum. The recovery system can't be checked like that, so the user is told to use only Microsoft's ISO. Tested with real Windows 11 guests and the matching ISO, and with an ISO that doesn't match; a second build
(26300) was added to the tests. See [docs/repair.md](docs/repair.md). Open: other Windows versions, a real PC, damaged
manifests in Windows' store, and one unexplained freeze of the recovery system in a virtual machine.

**Phase 4, fourth part (2026-12-25).** Windows drives with BitLocker that the PC's TPM unlocks. After a repair Windows starts without the
recovery key, except when the boot configuration has to name another partition; then it asks once. Windows' own tools run on such drives
too: the 48-digit key crosses the restart in two halves, one on the PC and one on the stick, and both are deleted afterwards. A borrowed
recovery system now goes to the PC's recovery partition when the Windows drive is damaged or encrypted. Tested with one real Windows 11 (build 26200) and a
virtual TPM. See [docs/repair.md](docs/repair.md). Open: Secure Boot (PCR 7), TPM with a PIN, a real PC.

**Phase 5, first part (2026-12-29).** The same source gives the same ISO: two full builds, one from a Windows folder with an old cache and one
from a Linux folder from nothing, were the same byte for byte. All Debian packages now come from one dated state, which has to be moved
forward by hand for security updates. See [docs/reproducible.md](docs/reproducible.md). Open: the comparison between different PCs; the
fine-tuned model isn't published, so a Standard ISO built elsewhere still differs in that file.

*Finding:* UEFI firmware based on EDK II repairs a GPT with one good copy by itself at power-on. Phase 2 must read the
table again right before repairing it.

---

## 16. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Shim/CA rollover or SBAT revocation stops the USB from booting on some machines | High | Track Debian shim, CI on all CA variants, monthly releases, clear docs for enabling the 3rd-party CA |
| The AI suggests a harmful fix | High | Closed playbook set, schema validation, policy gate, R3 never auto, verification + rollback, eval gate |
| A repair makes things worse (data loss) | High | Read-only default, backups before every write, failing-disk "clone first" rule, dry run, undo |
| BitLocker recovery prompt after boot changes | Medium | Mandatory key check before boot-chain writes. |
| Offline bcdboot breaks across Windows builds | Medium | Use WinRE `bcdboot` when available. Offline path behind confirmation until well tested. |
| Windows test images can't be used in public CI | Medium | Self-hosted runner with evaluation media. Images are never published. |
| Model too slow on old CPUs | Medium | Lite model, rules-only fallback, short outputs, model loading in parallel with scans |
| New hardware not supported by the stable kernel | Medium | Backports-kernel edition, monthly rebuilds, hardware report tool |
| License contamination (non-free model, copied KB text) | Medium | License manifest per component, `reuse`/scancode in CI, original-text KB policy |
| Out-of-tree drivers (ZFS, some RAID) unavailable under SB | Low | Documented limitation until phase 6. MOK path for power users. |

---

## 17. Open questions for the project owner

1. **Project name and branding:** keep "SystemRevive"? Check for trademark conflicts before the first public release.
2. **Firmware editions:** ship both the default and Libre editions, or default only?
3. **Hosting:** GitHub, Codeberg, or self-hosted? Where should model weights be mirrored (Hugging Face, GitHub Releases, own mirror)?
4. **Windows Server and domain-joined PCs:** in scope for 1.0, or later?
5. **Remote technician features** (SSH, LAN web UI): in 1.0, or post-1.0?
6. **Languages** for UI and KB at 1.0.
7. **Hardware lab budget**, and whether community testers should get early builds.
