// auto refresh page when some job is running so user can see when its done
var running = document.getElementById("job-running");
if (running) {
    setTimeout(function () {
        location.reload();
    }, 15000);
}

// confirm before removing a source
document.querySelectorAll(".confirm-btn").forEach(function (btn) {
    btn.addEventListener("click", function (e) {
        if (!confirm("Are you sure?")) {
            e.preventDefault();
        }
    });
});

// disable submit button after click, so user dont click twice
document.querySelectorAll("form").forEach(function (f) {
    f.addEventListener("submit", function () {
        var b = f.querySelector("button[type=submit]");
        if (b && !b.classList.contains("no-disable")) {
            setTimeout(function () { b.disabled = true; b.innerText = "Please wait..."; }, 10);
        }
    });
});
