"""Nepal Road Repair. GPL-3.0-or-later. Data licensing in samples/NOTICE.txt."""


def classFactory(iface):
    from .window import Plugin

    return Plugin(iface)
