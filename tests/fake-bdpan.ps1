param([Parameter(ValueFromRemainingArguments = $true)][string[]]$CliArgs)
$command = $CliArgs[0]
if ($command -eq 'whoami') { '认证状态: 已登录'; exit 0 }
if ($command -eq 'ls') {
    $path = $CliArgs[1]
    if ($path -eq '电脑游戏更新合集') {
        '[{"name":"8月11号电脑游戏合集（内存不够？新用户用手机版保存领1TB内存）","isdir":1},{"name":"8月12号电脑游戏合集（内存不够？新用户用手机版保存领1TB内存）","isdir":1}]'
    } elseif ($path -eq 'Switch游戏更新合集') {
        '[{"name":"8月12号Switch游戏合集（内存不够？新用户用手机版保存领1TB内存）","isdir":1}]'
    } else { '{"name":"verified","isdir":1}' }
    exit 0
}
'{"status":"ok"}'
