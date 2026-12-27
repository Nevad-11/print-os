"""PRINT OS Bridge: this engine, without its interface, linked to a PRINT OS Cloud workspace.

It runs in the workshop, next to the printers, with the engine's own drivers, monitor, discovery, database and
credential store. It only adds the link: an outgoing connection, a journal of what the cloud has not received yet,
and a short closed list of commands (protocol.py). Without Internet it keeps following the printers.
"""
