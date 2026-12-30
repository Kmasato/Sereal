<script lang="ts">
    import { onMount, onDestroy } from "svelte";
    import { portStore } from "$lib/stores/portStore.svelte";
    import { Terminal } from "@xterm/xterm";
    import { SearchAddon } from "@xterm/addon-search";
    import { FitAddon } from "@xterm/addon-fit";
    import { listen } from "@tauri-apps/api/event";
    import { invoke } from "@tauri-apps/api/core";

    import ConnectionButton from "$lib/components/ConnectionButton.svelte";
    import SearchBar from "$lib/components/SearchBar.svelte";
    import type { ConnectionState } from "./types";
    import scrollBottomIcon from "$lib/assets/scroll_bottom.svg";
    import clearIcon from "$lib/assets/eraser.svg";

    import "@xterm/xterm/css/xterm.css";

    let {
        clientId,
        initialPortName = "",
        onConnected = null,
    } = $props<{
        clientId: string;
        initialPortName?: string;
        onConnected?: (portName: string) => void;
    }>();

    let availablePorts: string[] = $state([]);
    let selectedPort: string = $state(initialPortName);
    let connectedPort: string = $state("");
    let selectedBaudRate: number = $state(115200);
    let connectionState: ConnectionState = $state("invalid");
    let sendText: string = $state("");

    let termiailElement: HTMLDivElement;
    let terminal: Terminal | null = null;
    let searchAddon = $state<SearchAddon | null>(null);
    let fitAddon: FitAddon | null = null;
    let resizeObserver: ResizeObserver | null = null;
    let unlisten: (() => void) | null = null;
    let unlistenStatus: (() => void) | null = null;
    let showSearchBar = $state(false);

    async function sendData() {
        if (!sendText || connectionState !== "connected") return;

        try {
            await invoke("send", {
                clientId: clientId,
                data: sendText,
            });
            sendText = "";
        } catch (e) {
            console.error("Failed to send data:", e);
        }
    }

    function handleKeyDown(event: KeyboardEvent) {
        if (event.key === "Enter" && !event.isComposing) {
            sendData();
        }
    }

    function scrollToBottom() {
        if (terminal) {
            terminal.scrollToBottom();
        }
    }

    function clearTerminal() {
        if (terminal) {
            terminal.clear();
        }
    }

    $effect(() => {
        portStore.setPort(clientId, selectedPort);
    });

    async function refreshPorts() {
        const allPorts: string[] = await invoke("get_ports");

        // 接続済みの Port は get_ports に含まれない
        // 自身のタブで接続している Port はドロップダウンリストに表示させたいため、allPortsに追加する
        const currentPort = connectedPort || selectedPort;
        if (currentPort) {
            allPorts.unshift(currentPort);
        }

        // 他のタブで選択済みの Port はドロップダウンリストから除外する
        const usedPorts = portStore.getUserPortsExcept(clientId);

        availablePorts = allPorts.filter((port) => {
            if (port === currentPort) {
                return true; // 自身のタブで選択済みのポートはリストに追加する
            }
            return !usedPorts.has(port); // 他のタブで選択済みのポートであれば除外する
        });
    }

    async function handleConnectToggle() {
        if (connectionState == "connected") {
            await disconnect();
        } else {
            await connect();
        }
    }

    async function connect() {
        if (!selectedPort) return;
        if (connectionState == "connected") {
            console.log(
                "Call connect but connection station is already opend.",
            );
            return;
        }

        // 接続処理
        let connectionSuccess = await invoke("connect", {
            clientId: clientId,
            portName: selectedPort,
            baudRate: selectedBaudRate,
        });

        if (connectionSuccess) {
            console.log("Connected to", selectedPort);

            // 接続成功を親に通知
            if (onConnected) {
                onConnected(selectedPort);
            }

            connectionState = "connected";
            connectedPort = selectedPort;
        } else {
            console.error("Failed to connect to", selectedPort);
        }
    }

    async function disconnect() {
        if (!connectedPort) {
            console.warn("Not opened port");
            return;
        }
        let disconnectionSuccess = await invoke("disconnect", {
            clientId: clientId,
        });

        if (disconnectionSuccess) {
            console.log("Disconnected from", connectedPort);
            connectedPort = "";
            connectionState = "disconnected";
        } else {
            console.error("Failed to disconnect from", connectedPort);
        }
    }

    function initTerminal() {
        // ターミナルのインスタンス化
        terminal = new Terminal({
            convertEol: true,
            disableStdin: true,
            allowProposedApi: true,
            fontSize: 14,
            theme: {
                background: "#1e1e1e",
            },
        });

        fitAddon = new FitAddon();
        terminal.loadAddon(fitAddon);
        terminal.open(termiailElement);

        searchAddon = new SearchAddon();
        terminal.loadAddon(searchAddon);

        terminal.attachCustomKeyEventHandler((event: KeyboardEvent) => {
            // Ctrl+F で検索バーを開く
            if (event.type === "keydown" && isSearchShortcut(event)) {
                portStore.setActiveTab(clientId);
                event.preventDefault();
                return false;
            }
            // Ctrl+C で選択範囲をコピーする
            if (
                event.type === "keydown" &&
                isCopyShortcut(event) &&
                terminal?.hasSelection()
            ) {
                event.preventDefault();
                copySelection();
                return false;
            }
            return true;
        });

        resizeObserver = new ResizeObserver(() => {
            if (fitAddon) {
                fitAddon.fit();
            }
        });
        resizeObserver.observe(termiailElement);

        // データ受信リスナーの登録
        listen("serial-data", (event) => {
            const payload = event.payload as {
                clientId: string;
                text: string;
            };
            if (payload.clientId === clientId && terminal) {
                // ログの上書き回避のために、CRLF(\r\n)以外の単独の復帰コード \r は無視して表示
                terminal.write(payload.text.replace(/\r(?!\n)/g, ""));
            }
        }).then((fn) => {
            unlisten = fn;
        });

        // 接続ステータス変更のリスナーの登録
        // ユーザーの操作以外で内部状態が変わった場合にバックグラウンドと同期するための処理
        listen("connection-status-changed", (event) => {
            const payload = event.payload as {
                clientId: string;
                status: ConnectionState;
            };
            if (payload.clientId === clientId && terminal) {
                connectionState = payload.status;
                console.log("Connection status changed:", payload.status);
            }
        }).then((fn) => {
            unlistenStatus = fn;
        });
    }

    async function cleanupTerminal() {
        await disconnect();
        await invoke("unregister_handler", { clientId: clientId });

        if (unlisten) {
            unlisten();
            unlisten = null;
        }
        if (terminal) {
            terminal.dispose();
            terminal = null;
        }
        if (fitAddon) {
            fitAddon = null;
        }
        if (searchAddon) {
            searchAddon = null;
        }
    }

    function isSearchShortcut(event: KeyboardEvent): boolean {
        const isFKey =
            event.code === "KeyF" || event.key === "f" || event.key === "F";
        const isControlOrCmdKey = event.ctrlKey || event.metaKey;
        return isFKey && isControlOrCmdKey;
    }

    function isCopyShortcut(event: KeyboardEvent): boolean {
        const isCKey =
            event.code === "KeyC" || event.key === "c" || event.key === "C";
        const isControlOrCmdKey = event.ctrlKey || event.metaKey;
        return isCKey && isControlOrCmdKey && !event.altKey;
    }

    async function copySelection() {
        if (!terminal || !terminal.hasSelection()) return;

        const selection = terminal.getSelection();
        if (!selection) return;

        try {
            await navigator.clipboard.writeText(selection);
        } catch (e) {
            console.error("Failed to copy selection:", e);
        }
    }

    function toggleSearchBar() {
        showSearchBar = !showSearchBar;
    }

    function handleGlobalKeyDown(event: KeyboardEvent) {
        if (isSearchShortcut(event)) {
            if (portStore.isActiveTab(clientId)) {
                event.preventDefault();
                toggleSearchBar();
            }
        }
    }

    function closeSearchBar() {
        showSearchBar = false;
        terminal?.focus();
    }

    // Golden Layout からサイズ変更通知を受けた時に実行する関数
    export function fit() {
        if (fitAddon) {
            fitAddon.fit();
        }
    }

    onMount(() => {
        portStore.setActiveTab(clientId);
        invoke("register_handler", { clientId: clientId });
        refreshPorts();
        initTerminal();
        window.addEventListener("keydown", handleGlobalKeyDown);
    });

    onDestroy(() => {
        portStore.removePort(clientId);
        cleanupTerminal();
        window.removeEventListener("keydown", handleGlobalKeyDown);
    });
</script>

<!-- svelte-ignore a11y_click_events_have_key_events -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div
    class="tab-content"
    onclick={() => portStore.setActiveTab(clientId)}
    onfocusin={() => portStore.setActiveTab(clientId)}
>
    <!-- 上部メニューバー (ツールバー) -->
    <div class="menu-bar">
        <div class="menu-item port-item">
            <label for="port-select">Port:</label>
            <!--
            refreshPorts() が非同期処理であり、
            表示処理が先行した場合に古い状態が表示される場合があるため、
            mousedownではなく、mouseenterで更新する
            -->
            <select
                id="port-select"
                bind:value={selectedPort}
                onmouseenter={refreshPorts}
                onchange={async () => {
                    if (connectedPort) {
                        await disconnect();
                    }
                    await connect();
                }}
            >
                {#if availablePorts.length === 0}
                    <option value="">No ports detected</option>
                {:else}
                    {#if !selectedPort}<option value="" disabled hidden>
                            Select Port
                        </option>{/if}
                    {#each availablePorts as port}
                        <option value={port}>{port}</option>
                    {/each}
                {/if}
            </select>
        </div>

        <div class="menu-item baud-item">
            <label for="baud-select">Baud Rate:</label>
            <select id="baud-select" bind:value={selectedBaudRate}>
                <option value={9600}>9600</option>
                <option value={19200}>19200</option>
                <option value={38400}>38400</option>
                <option value={57600}>57600</option>
                <option value={115200}>115200</option>
            </select>
        </div>

        <div class="connect-wrapper" onclick={handleConnectToggle}>
            <ConnectionButton state={connectionState} />
        </div>

        <button
            class="clear-button"
            onclick={clearTerminal}
            title="Clear terminal"
        >
            <img src={clearIcon} alt="Clear terminal" class="clear-icon" />
        </button>

        <button
            class="scroll-bottom-button"
            onclick={scrollToBottom}
            title="Scroll to bottom"
        >
            <img
                src={scrollBottomIcon}
                alt="Scroll to bottom"
                class="scroll-bottom-icon"
            />
        </button>
    </div>

    <!-- シリアル送信 -->
    <div class="send-bar">
        <input
            type="text"
            class="send-input"
            placeholder="Type in message to send to the serial port."
            bind:value={sendText}
            onkeydown={handleKeyDown}
        />
        <button class="send-button" onclick={sendData}>Send</button>
    </div>

    <!-- 受信データの描画領域 -->
    <div class="terminal-area">
        {#if showSearchBar}
            <SearchBar {searchAddon} {terminal} onClose={closeSearchBar} />
        {/if}

        <div
            class="serialport-tab-container"
            class:hidden={connectionState === "invalid"}
            bind:this={termiailElement}
        ></div>
    </div>
</div>

<style>
    .tab-content {
        width: 100%;
        height: 100%;
        display: flex;
        flex-direction: column;
        background-color: #1e1e1e;
        color: #cccccc;
        box-sizing: border-box;
    }

    /* 上部メニューバー */
    .menu-bar {
        display: flex;
        flex-direction: row;
        gap: 8px;
        align-items: center;
        padding: 3px 12px 2px 12px;
        background-color: #3b3b3b;
        box-sizing: border-box;
        border-top: 1px solid #555555;
        border-left: 1px solid #555555;
        border-right: 1px solid #555555;
    }

    .send-bar {
        display: flex;
        flex-direction: row;
        gap: 4px;
        align-items: center;
        padding: 0 12px 2px 8px;
        background-color: #3b3b3b;
        border-bottom: 1px solid #3c3c3c;
        border-left: 1px solid #555555;
        border-right: 1px solid #555555;
        box-sizing: border-box;
    }

    .send-input {
        flex: 1;
        max-width: 500px;
        background-color: #1e1e1e;
        color: #cccccc;
        border: 1px solid #3c3c3c;
        border-radius: 4px;
        padding: 3px 5px;
        font-size: 12px;
        outline: none;
        box-sizing: border-box;
    }

    .send-input:focus {
        border-color: #cccccc;
    }

    .send-input:disabled {
        opacity: 0.5;
        cursor: not-allowed;
    }

    .send-button {
        background-color: #6c6c6c;
        color: #ffffff;
        border: none;
        border-radius: 4px;
        padding: 4px 7px;
        font-size: 10px;
        cursor: pointer;
        transition:
            filter 0.2s,
            transform 0.1s;
        box-sizing: border-box;
    }

    .send-button:hover {
        filter: brightness(1.5);
    }

    .menu-item {
        display: flex;
        flex-direction: row;
        align-items: center;
        gap: 5px;
    }

    .menu-item.port-item {
        flex: 0 1 auto;
        min-width: 105px;
        max-width: 240px;
    }

    #port-select {
        width: 100%;
        min-width: 0;
        text-overflow: ellipsis;
    }

    .menu-item.baud-item,
    .connect-wrapper,
    .clear-button,
    .scroll-bottom-button {
        flex-shrink: 0;
    }

    .clear-button,
    .scroll-bottom-button {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 26px;
        height: 17px;
        background-color: #6c6c6c;
        border: 1px solid rgba(255, 255, 255, 0.1);
        border-radius: 10%;
        cursor: pointer;
        padding: 0;
        box-sizing: border-box;
        transition:
            filter 0.2s,
            transform 0.1s;
        outline: none;
    }

    .clear-button:hover,
    .scroll-bottom-button:hover {
        filter: brightness(1.5);
    }

    .clear-button:active,
    .scroll-bottom-button:active {
        transform: scale(0.95);
        filter: brightness(0.9);
    }

    .clear-icon,
    .scroll-bottom-icon {
        width: 12px;
        height: 12px;
    }

    .menu-item label {
        font-size: 0.75rem;
        color: #aaaaaa;
        white-space: nowrap;
    }

    select {
        background-color: #3c3c3c;
        color: #cccccc;
        border: 1px solid #555555;
        padding: 3px 6px;
        border-radius: 3px;
        font-size: 0.8rem;
        outline: none;
    }

    select:focus {
        border-color: #cccccc;
    }

    select:disabled {
        opacity: 0.6;
        background-color: #252526;
        color: #888888;
        border-color: #444444;
        cursor: not-allowed;
    }

    /* 下部ターミナル領域 */
    .terminal-area {
        flex: 1 1 0;
        min-height: 0;
        width: 100%;
        position: relative;
        overflow: hidden;
        border-left: 1px solid #555555;
        border-right: 1px solid #555555;
        box-sizing: border-box;
    }

    .placeholder-message {
        position: absolute;
        top: 50%;
        left: 50%;
        transform: translate(-50%, -50%);
        text-align: center;
        color: #777777;
        font-size: 0.9rem;
        padding: 20px;
        pointer-events: none;
    }

    .serialport-tab-container {
        position: absolute;
        inset: 5px;
        padding: 0;
        box-sizing: border-box;
    }

    .hidden {
        display: none;
    }
</style>
