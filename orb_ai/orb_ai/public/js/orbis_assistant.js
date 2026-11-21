(() => {
	const ROOT_ID = "orb-ai-assistant";
	const API_URL = "http://localhost:8000/api/voice/text-query";
	const suggestions = [
		"Mere available stock ka summary do",
		"Aaj ke manufacturing work orders dikhao",
		"Mere ERPNext permissions kya hain?",
	];

	function element(tag, className, text) {
		const node = document.createElement(tag);
		if (className) node.className = className;
		if (text !== undefined) node.textContent = text;
		return node;
	}

	function mountAssistant() {
		if (!document.body || document.getElementById(ROOT_ID)) return;
		if (!window.frappe || frappe.session?.user === "Guest") return;

		const root = element("div");
		root.id = ROOT_ID;
		root.innerHTML = `
			<button class="orb-ai-launcher" type="button" aria-label="Open ORB AI assistant" aria-expanded="false">
				<span class="orb-ai-launcher-core" aria-hidden="true"></span>
				<span class="orb-ai-launcher-label">ORB</span>
			</button>
			<section class="orb-ai-panel" aria-label="ORB AI assistant" aria-hidden="true">
				<header class="orb-ai-header">
					<div class="orb-ai-brand-mark" aria-hidden="true"><span></span></div>
					<div class="orb-ai-heading"><strong>ORB Assistant</strong><span><i></i> ERPNext connected</span></div>
					<button class="orb-ai-close" type="button" aria-label="Close assistant">×</button>
				</header>
				<div class="orb-ai-greeting"><span class="orb-ai-eyebrow">ORBIS ERP · AI ASSISTANT</span><h2>Assalam-o-alaikum</h2><p>ERPNext ke bare mein poochhein ya koi kaam batayein.</p></div>
				<div class="orb-ai-messages" role="log" aria-live="polite" aria-label="Conversation">
					<div class="orb-ai-message orb-ai-message-assistant"><span class="orb-ai-message-label">ORB</span><div class="orb-ai-bubble">Main aapki Stock, Purchase, Manufacturing aur ERPNext tasks mein madad ke liye tayyar hoon.</div></div>
				</div>
				<div class="orb-ai-suggestions" aria-label="Try asking">
					${suggestions.map((text) => `<button type="button" class="orb-ai-suggestion" data-prompt="${text}">${text}</button>`).join("")}
				</div>
				<form class="orb-ai-composer">
					<textarea rows="1" aria-label="Message ORB" placeholder="Message ORB…" maxlength="2000"></textarea>
					<div class="orb-ai-composer-actions">
						<button class="orb-ai-mic" type="button" aria-label="Dictate a message" title="Speak a message">🎙</button>
						<span class="orb-ai-hint">Enter to send · Shift+Enter for new line</span>
						<button class="orb-ai-send" type="submit" aria-label="Send message" title="Send">↑</button>
					</div>
				</form>
				<div class="orb-ai-footer">AI responses can be mistaken. Review ERP actions before relying on them.</div>
			</section>`;
		document.body.appendChild(root);

		const launcher = root.querySelector(".orb-ai-launcher");
		const panel = root.querySelector(".orb-ai-panel");
		const closeButton = root.querySelector(".orb-ai-close");
		const form = root.querySelector(".orb-ai-composer");
		const input = form.querySelector("textarea");
		const sendButton = form.querySelector(".orb-ai-send");
		const micButton = form.querySelector(".orb-ai-mic");
		const messages = root.querySelector(".orb-ai-messages");
		const serviceLabel = root.querySelector(".orb-ai-heading > span");
		const serviceDot = serviceLabel.querySelector("i");
		fetch("http://localhost:8000/api/health", { credentials: "include" })
			.then((response) => {
				if (!response.ok) throw new Error("ORB service unavailable");
				serviceLabel.lastChild.textContent = " ORB AI online";
			})
			.catch(() => {
				serviceLabel.lastChild.textContent = " ORB AI offline";
				serviceDot.classList.add("orb-ai-offline");
			});

		const setOpen = (open) => {
			root.classList.toggle("orb-ai-open", open);
			launcher.setAttribute("aria-expanded", String(open));
			panel.setAttribute("aria-hidden", String(!open));
			if (open) window.setTimeout(() => input.focus(), 120);
		};
		launcher.addEventListener("click", () => setOpen(!root.classList.contains("orb-ai-open")));
		closeButton.addEventListener("click", () => setOpen(false));
		root.querySelectorAll(".orb-ai-suggestion").forEach((button) => {
			button.addEventListener("click", () => {
				input.value = button.dataset.prompt || "";
				input.focus();
			});
		});
		input.addEventListener("keydown", (event) => {
			if (event.key === "Enter" && !event.shiftKey) {
				event.preventDefault();
				form.requestSubmit();
			}
		});
		input.addEventListener("input", () => {
			input.style.height = "auto";
			input.style.height = `${Math.min(input.scrollHeight, 112)}px`;
		});
		micButton.addEventListener("click", () => startDictation(micButton, input));

		form.addEventListener("submit", async (event) => {
			event.preventDefault();
			const query = input.value.trim();
			if (!query || sendButton.disabled) return;
			input.value = "";
			input.style.height = "auto";
			appendMessage(messages, "user", query);
			const pending = appendPending(messages);
			sendButton.disabled = true;
			root.classList.add("orb-ai-busy");
			try {
				const response = await fetch(API_URL, {
					method: "POST",
					credentials: "include",
					headers: { "Content-Type": "application/json" },
					body: JSON.stringify({ query, session_id: getFrappeSessionId() }),
				});
				const payload = await response.json();
				if (!response.ok) {
					throw new Error(payload.detail || payload.reason || `ORB service returned ${response.status}`);
				}
				pending.remove();
				appendMessage(messages, "assistant", payload.response_text || "I couldn't prepare a response.");
			} catch (error) {
				pending.remove();
				const message = error instanceof TypeError
					? "ORB AI service se connection nahi ho raha. Docker mein ai-backend service check karein."
					: error.message;
				appendMessage(messages, "assistant", message, true);
			} finally {
				sendButton.disabled = false;
				root.classList.remove("orb-ai-busy");
				input.focus();
			}
		});
	}

	function getFrappeSessionId() {
		if (window.frappe?.session?.sid) return window.frappe.session.sid;
		const match = document.cookie.match(/(?:^|;\s*)sid=([^;]+)/);
		return match ? decodeURIComponent(match[1]) : null;
	}

	function appendMessage(container, role, text, isError = false) {
		const message = element("div", `orb-ai-message orb-ai-message-${role}${isError ? " orb-ai-error" : ""}`);
		message.appendChild(element("span", "orb-ai-message-label", role === "user" ? "YOU" : "ORB"));
		message.appendChild(element("div", "orb-ai-bubble", text));
		container.appendChild(message);
		container.scrollTop = container.scrollHeight;
		return message;
	}

	function appendPending(container) {
		const pending = element("div", "orb-ai-message orb-ai-message-assistant orb-ai-pending");
		pending.appendChild(element("span", "orb-ai-message-label", "ORB"));
		const bubble = element("div", "orb-ai-bubble");
		bubble.innerHTML = "<span></span><span></span><span></span>";
		pending.appendChild(bubble);
		container.appendChild(pending);
		container.scrollTop = container.scrollHeight;
		return pending;
	}

	function startDictation(button, input) {
		const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
		if (!SpeechRecognition) {
			input.placeholder = "Voice input isn't supported in this browser. Type your message instead.";
			return;
		}
		const recognition = new SpeechRecognition();
		recognition.lang = navigator.language || "en-US";
		recognition.interimResults = false;
		recognition.maxAlternatives = 1;
		button.classList.add("orb-ai-listening");
		button.setAttribute("aria-label", "Listening");
		recognition.onresult = (event) => {
			input.value = event.results[0][0].transcript;
			input.dispatchEvent(new Event("input", { bubbles: true }));
			input.focus();
		};
		recognition.onerror = () => {
			input.placeholder = "Mic access nahi mila. Type karke message bhejein.";
		};
		recognition.onend = () => {
			button.classList.remove("orb-ai-listening");
			button.setAttribute("aria-label", "Dictate a message");
		};
		recognition.start();
	}

	function boot() {
		mountAssistant();
		if (!document.getElementById(ROOT_ID)) {
			let attempts = 0;
			const timer = window.setInterval(() => {
				mountAssistant();
				if (document.getElementById(ROOT_ID) || ++attempts > 40) window.clearInterval(timer);
			}, 250);
		}
	}

	if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot, { once: true });
	else boot();
	if (window.frappe?.router?.on) frappe.router.on("change", mountAssistant);
})();
