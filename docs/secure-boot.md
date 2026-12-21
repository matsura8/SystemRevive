# Secure Boot and SystemRevive

SystemRevive boots with Secure Boot turned on. You don't need to turn it off.

## How the boot chain is trusted

```
PC firmware (db: Microsoft certificates)
  └─ shimx64.efi        signed by Microsoft (UEFI "3rd-party" CA), built by Debian
       └─ grubx64.efi   signed by Debian, checked by shim
            └─ vmlinuz  signed by Debian, checked by shim/GRUB
                 └─ kernel modules, signed by Debian (kernel lockdown enforced)
```

SystemRevive adds no unsigned code to this chain. Its own tools run as normal
programs inside the booted system.

## When the USB stick doesn't start with Secure Boot on

**"Secured-core" PCs** (some Lenovo ThinkPads, Microsoft Surface, and others)
ship with the Microsoft 3rd-party UEFI CA turned off. They only trust Windows.
In the firmware setup, look for an option like:

- Lenovo: *Security → Secure Boot → Allow Microsoft 3rd Party UEFI CA*
- Microsoft Surface: *Security → Secure Boot → Microsoft & 3rd party CA*
- Dell / HP: usually trusted by default. If not, look under *Secure Boot → Expert Key Management*.

Turn it on, save, and boot from the stick again. You can turn it off again afterwards.

**Old firmware** that was never updated may lack the newer Microsoft keys, and
firmware whose revocation list (dbx/SBAT) was updated may refuse an old copy of
SystemRevive. Download the current release first.

## What we test

Every release is boot-tested in virtual machines against these firmware key setups:

| Setup | Expected |
|---|---|
| Legacy BIOS | boots |
| UEFI, Secure Boot off | boots |
| Secure Boot, 2011 Microsoft CAs only (most PCs sold before 2024) | boots |
| Secure Boot, 2023 Microsoft CAs only (new or updated PCs) | boots |
| Secure Boot, both CA generations | boots |
| Secure Boot without the 3rd-party CA ("Secured-core" default) | refused by firmware |

See `tests/vm/firmware.py` for the exact certificate sets.

## Limits while Secure Boot is on

The kernel runs in *lockdown* mode. A few low-level tools are restricted:
writing CPU model-specific registers, reading `/dev/mem`, and flashing firmware
from inside the OS. Memtest86+ is not signed for shim, so under Secure Boot
SystemRevive uses an in-system memory test instead. See PLAN.md §4.2.
