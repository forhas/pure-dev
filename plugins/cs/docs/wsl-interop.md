# Windows programs do not start from WSL

`cs ui` in WSL fails with:

```
OSError: [Errno 8] Exec format error: '/mnt/c/Program Files/Google/Chrome/Application/chrome.exe'
```

Since 1.0.1 it prints the window's address instead, with a line that names this section. **Open**
and **Talk it through** fail the same way ("No terminal opened").

WSL's interop, which starts Windows programs, is not registered. `systemd=true` in `/etc/wsl.conf`
is a known trigger. Check it in WSL:

```
cmd.exe /c ver
```

It must print the Windows version. If it fails with the same error, register interop:

```
sudo sh -c 'echo :WSLInterop:M::MZ::/init:PF > /proc/sys/fs/binfmt_misc/register'
```

That lasts until WSL restarts. To keep it after a restart:

```
echo ':WSLInterop:M::MZ::/init:PF' | sudo tee /etc/binfmt.d/WSLInterop.conf
```

If that does not help, run `wsl --shutdown` in Windows PowerShell, then open WSL again. **This stops
every WSL session**, and everything running in them.

Then run `cs ui` inside WSL again, from any terminal. The project can stay on the WSL file system.
`cs` never runs these commands itself.
