#!/bin/sh
# Safe search for the SystemRevive boot medium (PLAN.md §9).
#
# live-boot sources these files in order, so this find_livefs replaces the
# stock one from 9990-misc-helpers.sh. The stock version mounts every partition
# it finds until one holds the live system. Even with "-o ro", mounting ext4,
# XFS or btrfs replays the journal, which WRITES to the disk of the PC being
# rescued. USB sticks usually show up after internal disks, so on real hardware
# that would happen on most boots.
#
# Here only file systems without a journal are tried: iso9660/udf (DVD, or a
# stick written in raw mode) and FAT (files copied to a stick). live-boot calls
# this once a second for up to a minute, so a slow stick is still found.
#
# Printing anything but the mount point to stdout would break the caller.

find_livefs ()
{
	# A device named on the kernel command line was chosen by the user.
	if [ -n "${FROMISO}" ]
	then
		for _REVIVE_DEV in fromiso
		do
			check_dev "null" "" "skip_uuid_check" && return 0
		done
		return 1
	fi

	case "${LIVE_MEDIA}" in
		""|removable|removable-usb)
			;;

		*)
			for _REVIVE_DEV in "${LIVE_MEDIA}"
			do
				check_dev "null" "${_REVIVE_DEV}" "skip_uuid_check" && return 0
			done
			return 1
			;;
	esac

	# Partitions first, then whole disks and optical drives.
	_REVIVE_PARTS=""
	_REVIVE_DISKS=""
	for _REVIVE_SYS in /sys/class/block/*
	do
		_REVIVE_NAME="${_REVIVE_SYS##*/}"
		case "${_REVIVE_NAME}" in
			ram*|zram*|loop*|fd[0-9]*)
				continue
				;;
		esac
		if [ -e "${_REVIVE_SYS}/partition" ]
		then
			_REVIVE_PARTS="${_REVIVE_PARTS} ${_REVIVE_NAME}"
		else
			_REVIVE_DISKS="${_REVIVE_DISKS} ${_REVIVE_NAME}"
		fi
	done

	for _REVIVE_NAME in ${_REVIVE_PARTS} ${_REVIVE_DISKS}
	do
		_REVIVE_DEV="/dev/${_REVIVE_NAME}"
		[ -b "${_REVIVE_DEV}" ] || continue
		case "$(get_fstype "${_REVIVE_DEV}")" in
			iso9660|udf|vfat)
				check_dev "null" "${_REVIVE_DEV}" && return 0
				;;
		esac
	done

	return 1
}
