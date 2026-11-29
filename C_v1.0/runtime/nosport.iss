; Nosport 安装包脚本（由 runtime/_setup.py 生成，可直接用 ISCC 编译）
; 关键点：安装程序写出的文件不带"网络来源"标记（MOTW），
; 所以装完双击 Nosport.exe 不会再弹 SmartScreen。

#define MyName "Nosport"
#define MyVer "0.2.0"
#define MyExe "Nosport.exe"
#define SrcDir "..\dist\Nosport"

[Setup]
AppId={{8F3C2A61-9D74-4B2E-9E55-1C7A6B0D3F21}
AppName={#MyName}
AppVersion={#MyVer}
AppVerName={#MyName} {#MyVer}
AppPublisher=Nosport
AppPublisherURL=https://nosport.run
AppSupportURL=https://nosport.run
DefaultDirName={localappdata}\Programs\{#MyName}
DefaultGroupName={#MyName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\AAA_official verion
OutputBaseFilename=Nosport-{#MyVer}-win64-setup
SetupIconFile=..\assets\app_icon.ico
UninstallDisplayIcon={app}\{#MyExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ShowLanguageDialog=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Messages]
; 关键几步用中文，其余保留英文默认
WelcomeLabel1=欢迎安装 Nosport
WelcomeLabel2=这是「思博特校园跑」的电脑端助手。%n%n安装完成后，桌面会有快捷方式。%n%n注意：本程序只在 8:00–21:00 之间可用，使用时需要电脑微信里开着「思博特运动」小程序。
FinishedHeadingLabel=安装完成
FinishedLabel=已装好。双击桌面的 Nosport 就能用了。
ClickFinish=点击「完成」结束安装。

[Tasks]
Name: "desktopicon"; Description: "在桌面创建快捷方式"; GroupDescription: "附加任务："

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "① 先双击我解除锁定.bat"

[Icons]
Name: "{userdesktop}\{#MyName}"; Filename: "{app}\{#MyExe}"; Tasks: desktopicon
Name: "{userprograms}\{#MyName}"; Filename: "{app}\{#MyExe}"
Name: "{userprograms}\卸载 {#MyName}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#MyExe}"; Description: "现在启动 Nosport"; Flags: postinstall nowait skipifsilent
Filename: "{app}\使用说明.txt"; Description: "看一下使用说明"; Flags: postinstall shellexec skipifsilent unchecked
