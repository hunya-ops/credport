"""Portable encrypted backups. Only mapped credentials can cross the host boundary."""
import base64
import json
import os

import agent_setup
import backup_crypto
import installer
import profiles
import providers
from runtime import ConfigError, unique_object
import vault


def select(doc, services):
    if services is None:
        services = [key for key in providers.REGISTRY if key in doc]
    if (not isinstance(services, list) or not services
            or any(not isinstance(key, str) or key not in providers.REGISTRY or key not in doc for key in services)
            or len(set(services)) != len(services)):
        raise ConfigError('请选择已配置的服务，每项只能选择一次。')
    return profiles.validate({'version': 1, **{key: doc[key] for key in services}})


def summary(doc, credentials):
    counts = {}
    for row in providers.records(doc):
        count = counts.setdefault(row['service'], dict(entries=0, saved=0, missing=0))
        count['entries'] += 1
        for ref in row['refs'].values():
            count['saved' if credentials[ref] is not None else 'missing'] += 1
    return counts


def create(doc, services, password):
    """Caller holds profiles.locked(). Never enumerate unreferenced vault files."""
    backup_crypto.password_bytes(password)
    selected = select(doc, services)
    credentials = {}
    for ref, kind in profiles.references(selected).items():
        try:
            value = vault.read_secret(ref)
        except vault.StorageError as error:
            if error.status != 'not_found':
                raise
            # Preserve an explicitly empty slot, e.g. an account used only for SSH.
            credentials[ref] = None
        else:
            checked = vault.validate_secret(kind, value)
            credentials[ref] = base64.b64encode(checked).decode('ascii')
    if not any(credentials.values()):
        raise ConfigError('当前进程未读到可备份的凭据。请在可信终端核对权限，单独迁移映射可用 export。')
    payload = json.dumps(dict(profiles=selected, credentials=credentials),
                         ensure_ascii=False, separators=(',', ':')).encode()
    return backup_crypto.seal(payload, password), summary(selected, credentials)


def unpack(archive, password, services=None):
    # Authenticate before parsing any mappings or invoking credential validators.
    data = backup_crypto.unseal(archive, password)
    try:
        payload = json.loads(data.decode('utf-8'), object_pairs_hook=unique_object)
        if not isinstance(payload, dict) or set(payload) != {'profiles', 'credentials'}:
            raise ValueError
        doc = profiles.validate(payload['profiles'])
        credentials = payload['credentials']
        refs = profiles.references(doc)
        if not isinstance(credentials, dict) or credentials.keys() != refs.keys():
            raise ValueError
        for ref, value in credentials.items():
            if value is not None:
                if not isinstance(value, str):
                    raise ValueError
                credentials[ref] = base64.b64decode(value, validate=True)
    except (ValueError, RecursionError, TypeError):
        raise ConfigError('备份内容无效，请核对版本、映射和凭据引用。') from None

    selected = select(doc, services)
    checked = {}
    for ref, kind in profiles.references(selected).items():
        value = credentials[ref]
        checked[ref] = None if value is None else vault.validate_secret(kind, value)
    if not any(checked.values()):
        raise ConfigError('所选服务在备份中没有凭据。')
    return selected, checked


def merge(current, incoming):
    """Allow identical mappings and new records, never rebind an existing identity."""
    existing = {(row['service'], row['key']): row for row in providers.records(current)}
    for row in providers.records(incoming):
        service, key = row['service'], row['key']
        provider = providers.REGISTRY[service]
        previous = existing.get((service, key))
        if previous is not None:
            if previous != row:
                raise ConfigError(f'{provider.title} 已有同名配置且内容不同，已停止恢复。')
        else:
            provider.save(current.setdefault(service, {}), row['values'], None)
    return profiles.validate(current)


def restore(doc, credentials):
    """Caller holds profiles.locked(). Preflight and verify every host ciphertext before publication."""
    before = installer.existing(profiles.CONFIG)
    if before is not None:
        vault.private_path(profiles.CONFIG)
        try:
            current = profiles.validate(json.loads(before.decode('utf-8'), object_pairs_hook=unique_object))
        except (ValueError, RecursionError):
            raise ConfigError('本机映射无效，已停止恢复。') from None
        merged = merge(current, doc)
    else:
        merged = doc
    mapping = profiles.serialize(merged)
    if os.path.lexists(vault.STORE):
        vault.private_path(vault.STORE, directory=True)
    paths = {ref: vault.STORE / vault.credential_name(ref) for ref in credentials}
    for ref, path in paths.items():
        # Also reject an orphaned credential for a missing slot in the archive.
        if os.path.lexists(path):
            service = next(row['service'] for row in providers.records(doc) if ref in row['refs'].values())
            raise ConfigError(f'{providers.REGISTRY[service].title} 已有对应凭据文件，已停止恢复，未覆盖。')

    changes = [agent_setup.Change(paths[ref], None, vault.encrypt(ref, value))
               for ref, value in credentials.items() if value is not None]
    changes.append(agent_setup.Change(profiles.CONFIG, before, mapping))
    vault.STORE.mkdir(mode=0o700, exist_ok=True)
    vault.private_path(vault.STORE, directory=True)
    written = []
    try:
        for change in changes:
            if change.needed:
                installer.publish(change.path, change.after, change.before, mode=change.mode)
                written.append(change)
            if installer.existing(change.path) != change.after:
                raise ConfigError('恢复过程中目标文件已变化，请检查。')
    except (Exception, KeyboardInterrupt):
        agent_setup.rollback(written)
        raise
    return merged


def run(args, password):
    if args.action == 'backup':
        if os.path.lexists(args.path):
            raise ConfigError('备份文件已存在，请指定新路径。')
        with profiles.locked():
            archive, counts = create(profiles.current(), args.service, password)
        installer.publish(args.path, archive, None, mode=0o600)
        print('已生成加密备份。请将文件与密码分开保管。')
    else:
        if not args.path.is_file():
            raise ConfigError('请选择加密备份文件。')
        with args.path.open('rb') as stream:
            archive = stream.read(backup_crypto.LIMIT + 1)
        doc, credentials = unpack(archive, password, args.service)
        counts = summary(doc, credentials)
        if args.check:
            print('备份校验通过，未写入本机。')
        else:
            with profiles.locked():
                restore(doc, credentials)
            print('已恢复并核验本机密文。请运行 credport doctor，另行核对 MCP 授权。')
    for key, count in counts.items():
        print(f"{providers.REGISTRY[key].title}  配置 {count['entries']}  凭据 {count['saved']}  "
              f"备份未包含的凭据 {count['missing']}")
