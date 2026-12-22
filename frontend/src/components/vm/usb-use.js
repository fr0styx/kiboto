/**
 * VMs report 26: a USB device the NAS itself uses (a USB disk, the boot stick, the UPS cable) is
 * marked in the picker, and adding it to a machine asks first: it stops working for the NAS. The USB
 * network adapter the NAS's own connection runs through is never added (OS10-APPSVM-6): the server
 * refuses it too, when the settings are saved and at every start.
 */
import { t } from '../../i18n.js';
import { showConfirmToast, showToast } from '../../toast.js';

/** The note shown after the device's name, or "". */
export function usbUseNote(d) {
  if (d?.nas_use === 'network')
    return t('vmd.usb_use_network', "this Kiboto's own network connection: it can't be given to a machine");
  if (d?.nas_use === 'storage') return t('vmd.usb_use_storage', 'used by this Kiboto: a USB drive');
  if (d?.nas_use === 'ups') return t('vmd.usb_use_ups', 'used by this Kiboto: the UPS');
  return '';
}

/** Adds at once, or asks first for a device the NAS uses. */
export function confirmUsbUse(item, add) {
  if (!item?.nas_use) {
    add();
    return false;
  }
  if (item.nas_use === 'network') {
    showToast(
      t(
        'vmd.usb_q_network',
        "This USB network adapter carries this Kiboto's own connection. Given to the machine, this Kiboto would drop off the network, so it can't be added."
      ),
      'error'
    );
    return true;
  }
  const what =
    item.nas_use === 'ups'
      ? t(
          'vmd.usb_q_ups',
          'This is the UPS this Kiboto watches. Given to the machine, this Kiboto can no longer shut down safely on a power cut. Add it anyway?'
        )
      : t(
          'vmd.usb_q_storage',
          'This USB drive is used by this Kiboto (it may be the boot drive). Given to the machine, it disappears from this Kiboto. Add it anyway?'
        );
  showConfirmToast(what, () => add());
  return true;
}
