"""Read USB ancestry before opening a port. Never infer interface from a suffix."""
import plistlib
import subprocess


def ports(tree=None):
    if tree is None:
        tree = plistlib.loads(subprocess.check_output(
            ['/usr/sbin/ioreg', '-a', '-l', '-p', 'IOService'], timeout=15))
    found = []

    def walk(node, inherited):
        current = inherited.copy()
        for field in ('idVendor', 'idProduct', 'bInterfaceNumber',
                      'USB Serial Number', 'locationID'):
            if field in node:
                current[field] = node[field]
        port = node.get('IOCalloutDevice', '')
        if port.startswith('/dev/cu.') and 'idVendor' in current:
            found.append(dict(current, port=port))
        for child in node.get('IORegistryEntryChildren', []):
            walk(child, current)

    for root in ([tree] if isinstance(tree, dict) else tree):
        walk(root, {})
    return found


def business_port(config):
    candidates = [p for p in ports()
                  if p.get('idVendor') == 0x19D1 and p.get('idProduct') == 1
                  and p.get('bInterfaceNumber') == 7
                  and p.get('USB Serial Number') == config['usb_serial']
                  and (config.get('usb_location') is None
                       or p.get('locationID') == config['usb_location'])]
    if len(candidates) != 1:
        raise RuntimeError('business_port_missing_or_ambiguous')
    return candidates[0]['port']


if __name__ == '__main__':
    import json
    print(json.dumps(ports(), indent=2))
