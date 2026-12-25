"""Fingerprint local releases before dispatching a pinned job to an older launcher."""
import hashlib

from review_state import digest


# Map each supported historical job fingerprint to an independently checked
# snapshot including the launcher and UI. Early protocols covered only a subset.
ARCHIVES = {
    'c43fae66a05195feaf5d7d413c40fa39691f8e4c474bc8d19936f7d443e7f872':
        'c43fae66a05195feaf5d7d413c40fa39691f8e4c474bc8d19936f7d443e7f872',
    'e4de48b0aaa336d3a930b8c807edaddcfb3a3714fa43a6ad7f9e1183e55a8003':
        'e4de48b0aaa336d3a930b8c807edaddcfb3a3714fa43a6ad7f9e1183e55a8003',
    'ba41552d4f012ef0ba2c41af5032c0f10fc20c6b083a39c5a31d42102f1adaeb':
        'ba41552d4f012ef0ba2c41af5032c0f10fc20c6b083a39c5a31d42102f1adaeb',
    '186c9b744f575e16b3bd8c23b47349bbb8b6b233b4365b11003ada0e6152a5f5':
        '186c9b744f575e16b3bd8c23b47349bbb8b6b233b4365b11003ada0e6152a5f5',
    '76e670e494a93472ae43642aa1517607038954b057834de7e2f641d9b15bbbe6':
        '76e670e494a93472ae43642aa1517607038954b057834de7e2f641d9b15bbbe6',
    'd12eefad3486259088b53d0638f43a5789d74a2d26825e641b9f8362eb2b2163':
        'd12eefad3486259088b53d0638f43a5789d74a2d26825e641b9f8362eb2b2163',
    'd142e11f02a002139102dc997219a8cc3563dbf304cd3228c01552656cedbccf':
        'd142e11f02a002139102dc997219a8cc3563dbf304cd3228c01552656cedbccf',
    '42f5977880a8c62df27d0df7cb7aed80e3f4799f47e3f9ece296404163ad0e12':
        '42f5977880a8c62df27d0df7cb7aed80e3f4799f47e3f9ece296404163ad0e12',
    '2642fa7578dc31eca66bad813e3126a7a8b134f0043c2000c71e9932900dc013':
        '2642fa7578dc31eca66bad813e3126a7a8b134f0043c2000c71e9932900dc013',
    '493e4b914bd49eaf900ae0cb49163d9d41ed573b85b1db00914a9d5e52c6bd99':
        '493e4b914bd49eaf900ae0cb49163d9d41ed573b85b1db00914a9d5e52c6bd99',
    'ec561fea8c65728277edf42fc7987c829d1ba6b40896a0290fd5ad2a509ddf7d':
        'ec561fea8c65728277edf42fc7987c829d1ba6b40896a0290fd5ad2a509ddf7d',
    'c7221a40e0b7f16c35396a6d132b7f5059eff30c08090429ec2904ae4096d517':
        'c7221a40e0b7f16c35396a6d132b7f5059eff30c08090429ec2904ae4096d517',
    '280e7fcd5bb3baeb13f009c49400ea4676817739fc34a0a4008be6e84340d9d8':
        '280e7fcd5bb3baeb13f009c49400ea4676817739fc34a0a4008be6e84340d9d8',
    '1d2744213b4ec663c4fc08077220f1e866cbf167e9ce77b3c865139fd9d79717':
        '1d2744213b4ec663c4fc08077220f1e866cbf167e9ce77b3c865139fd9d79717',
    'd75680a99b4881ae2f9b466cfff723ff3e0379554857bbbb7e43d7b84ca7d82a':
        'd75680a99b4881ae2f9b466cfff723ff3e0379554857bbbb7e43d7b84ca7d82a',
    'b15b7a90ecd4105acefaea9683b3f6520df9dfd32c14b839daac07cebe56aa44':
        'b15b7a90ecd4105acefaea9683b3f6520df9dfd32c14b839daac07cebe56aa44',
    '0f3032bca64c5e3cea5c3452f91d4f9475c24eaf1b98ae80aaf7bd770089ecf9':
        '0f3032bca64c5e3cea5c3452f91d4f9475c24eaf1b98ae80aaf7bd770089ecf9',
    'dd593e2dfcaf8abd8df2392e0d1ecf01756fc03cfa1ec3e63e262ae28cd6d941':
        'dd593e2dfcaf8abd8df2392e0d1ecf01756fc03cfa1ec3e63e262ae28cd6d941',
    'd96fb5dc3fcee0ff8719fef1f23f82b2d1eddc553c76ee9cab591d37228a104e':
        'd96fb5dc3fcee0ff8719fef1f23f82b2d1eddc553c76ee9cab591d37228a104e',
    'f1437ab687fd33c9a05d464911f9ededc09b40e22bf3bb4590c979a066f58c7f':
        'f1437ab687fd33c9a05d464911f9ededc09b40e22bf3bb4590c979a066f58c7f',
    '14810e7a782dacef215989eadd32dd8e209b6363a06cec28f82f151c80c68e07':
        '14810e7a782dacef215989eadd32dd8e209b6363a06cec28f82f151c80c68e07',
    '0c4bb9632eac08d268498065ffcc90e087ca57c513b45facde7d3b916efe70b2':
        '0c4bb9632eac08d268498065ffcc90e087ca57c513b45facde7d3b916efe70b2',
    '039591660b297e84d47c4acb93727f8887322dcceede0f6ebd2e40eb90448fa1':
        'fd564398e1bb9e17304af28e75f6ead5688c87c8b6a84da11b52e3efb567eb1c',
    '14af435a6ea93707803495c229a1f9fb09ae89947463aebf4ab716777f4e66e1':
        '418ff843eeba44c810f2e7ecf553a4e27b70f94d3e7db11f580c2423505ed964',
    '154e39d95d29dbe258a830aef20357ccee7d4a11b1135f55cfadd6583c99f2aa':
        '72eeff3518ffd5e882e933834589c3ba51ea5fdb9f495be9e8e6d6c06634af2e',
    '1a5175f438e48c28649724919fc364485bd748c63427df5a770e8bf8634738b4':
        'b739fb5a9bb0917b9549793ad7db1db47c5505632494574a4e4f83a3a9ffc20f',
    '1b0258a594727249b4a88ed3e476cf8b1789aac48d29e857e75c88a49ff11199':
        'f45f3e071a587d4a9b09961c0da9e526c3d0c73240366c6f81b2e61b33b8f88f',
    '3770dab6304746fb5a57dc33e2986387544df80c26de35c82c2ec74dc3f004e5':
        'cab829052a390964daca7eedbbba7bb052686572cf56223f7df15640bd2b9981',
    '4d2060b6acfccec431996a20fb3402ebf5c7a32123d8439cf0e083f7018f57cf':
        '23c9d6ded400a441ed3b9811ee17b25f8600e1412a1a501c3c05fe152ad825db',
    '4de19fa29cd00b60e7e9e0eb82bbeb574aa2dccb924856b96d2e049f7e0226ab':
        '380c1a67f6e82d9a79d213b5bde68ec63757d9de6287fa779d28af3a28dcb74a',
    'a5cdee64d8fd57c281064fdd34066ebeff050273c104c2eec5e7f109411c38f9':
        '39304cc577dadde3864460a973108d89dadd2bfb8bb7e31e05ec4687991ca38d',
    'a7a2e0d7136ba00cbdfbd49327de5b2cbb0dff9ffc6f75168eec24db690a791c':
        '0945335b32cbd4a46ad89f76b0c935e5e394a476707c2fa94ccff7bf331eb359',
    'b20aca1827f95c4ac2e7915df3bec8f02034f4b1d8c0de9608d95e01e88d6740':
        'bb1339986d2a1a61824a87a26d4fb9eb2fd6825baa214ac918c70de8f188b4d1',
    'c1faa0cab81afb04de11d9ddea406dbe68f39aba0964ff1a99e5dd68b60d5ff4':
        '7c82d4a3335e98fdc884e51ed4aca79ad73bd193f31408c805794277f77adcf6',
    'e5dfc4f7a899aa73a1b92cd850b943c1d80529e9c0b6e1ab54ca4387186355c9':
        'f202209349987669be770aa39a6b32915a9b2154d75a6a86818cb6962e0c9f76',
    'eda1bd7ae1cce015913a5cd9d1152252f9efa0da2a1e4dbc93a179310bbf3a2d':
        '025d949a1a332689773738f5c16aa9b548a63140f89987cd195592bc5d73a565',
}


def runtime_digest(root):
    resources = ['assets/tool-parameters.json', 'assets/example.json', 'assets/reminder-draft.json',
                 'references/tools.md', 'references/scoring.md']
    for folder, extensions in (('scripts', {'.py','.mjs'}), ('inspector', {'.js','.html','.css','.svg'})):
        resources.extend(p.relative_to(root).as_posix() for p in (root/folder).glob('*')
                         if p.is_file() and p.suffix in extensions)
    hashes = {k:hashlib.sha256((root/k).read_bytes().replace(b'\r\n', b'\n')).hexdigest()
              for k in resources}
    # Older snapshots predate the local preset. Hash the workbook as binary.
    for preset in ('assets/gold-500.xlsx', 'assets/gold-tool-paths.json', 'assets/bumi2-actions.json', 'assets/preload-example.json'):
        if (root/preset).is_file():
            content = (root/preset).read_bytes()
            if preset.endswith('.json'):
                content = content.replace(b'\r\n', b'\n')
            hashes[preset] = hashlib.sha256(content).hexdigest()
    return digest(hashes)


def launcher(versions, protocol):
    """Read program bytes only. Never import an archive to find out its version."""
    expected = ARCHIVES.get(protocol) if isinstance(protocol,str) else None
    if not expected:
        raise ValueError('没有受支持的冻结版本，请使用原版程序或通过 view 只读查看')
    root = versions / protocol[:16]
    script = root / 'scripts' / 'launch.py'
    try:
        valid = script.is_file() and runtime_digest(root) == expected
    except OSError:
        valid = False
    if not valid:
        raise ValueError('归档程序缺失或与冻结版本不一致，已保留原任务。可使用 view 只读查看')
    return script
